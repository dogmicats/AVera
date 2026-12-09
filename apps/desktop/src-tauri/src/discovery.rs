//! Emby-Grade Zero-Config LAN Auto-Discovery (DESIGN_CLIENTS_PARITY.md §4.3.1).
//!
//! Two complementary native channels (zero extra crate dependencies):
//!   1. UDP 8781 broadcast (`AVERA_DISCOVER_V1`) with 0ms / 300ms / 800ms staggered rounds
//!      across `255.255.255.255`, directed `/24` subnet broadcasts, and `127.0.0.1`.
//!   2. Bounded concurrent `/24` subnet HTTP `GET :8780/api/v1/discover` fallback when UDP
//!      finds nothing or when the user requests a deep subnet scan (handles Docker default
//!      `bridge` mode and multicast-blocking routers within ~1.5s).
//!
//! Includes container fake-IP auto-correction (uses UDP sender IP + port when `advertise_url`
//! is unreachable/Docker-internal) and permanent `server_id` deduplication.

use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};
use std::io::{Read, Write};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, SocketAddrV4, TcpStream, ToSocketAddrs, UdpSocket};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

const DISCOVERY_MAGIC: &str = "AVERA_DISCOVER_V1";
const DISCOVERY_UDP_PORT: u16 = 8781;
const DEFAULT_HTTP_PORT: u16 = 8780;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiscoveredServer {
    pub service: String,
    pub server_id: String,
    pub server_name: String,
    pub version: String,
    pub port: u16,
    pub url: String,
    pub sender_ip: String,
    pub advertise_url: Option<String>,
    pub wan_url: Option<String>,
    pub sandbox_mode: bool,
    pub setup_required: bool,
    pub via: String,
    pub latency_ms: u64,
}

#[derive(Debug, Deserialize)]
struct WireDiscoverPayload {
    service: Option<String>,
    server_id: Option<String>,
    server_name: Option<String>,
    version: Option<String>,
    port: Option<u16>,
    advertise_url: Option<String>,
    wan_url: Option<String>,
    sandbox_mode: Option<bool>,
    setup_required: Option<bool>,
}

/// Detect local non-loopback, non-link-local IPv4 addresses via OS routing table & hostname.
fn detect_local_ipv4s() -> Vec<Ipv4Addr> {
    let mut found: Vec<Ipv4Addr> = Vec::new();
    let targets = [
        ("10.255.255.255", 1u16),
        ("192.0.2.1", 80u16),
        ("192.168.1.1", 80u16),
        ("172.16.0.1", 80u16),
    ];
    for (host, port) in targets {
        if let Ok(sock) = UdpSocket::bind("0.0.0.0:0") {
            if sock.connect((host, port)).is_ok() {
                if let Ok(SocketAddr::V4(v4)) = sock.local_addr() {
                    let ip = *v4.ip();
                    if is_usable_lan_ipv4(ip) && !found.contains(&ip) {
                        found.push(ip);
                    }
                }
            }
        }
    }
    if let Ok(host) = std::env::var("COMPUTERNAME").or_else(|_| std::env::var("HOSTNAME")) {
        if let Ok(addrs) = (host.as_str(), 0u16).to_socket_addrs() {
            for addr in addrs {
                if let IpAddr::V4(ip) = addr.ip() {
                    if is_usable_lan_ipv4(ip) && !found.contains(&ip) {
                        found.push(ip);
                    }
                }
            }
        }
    }
    found
}

fn is_usable_lan_ipv4(ip: Ipv4Addr) -> bool {
    !ip.is_loopback() && !ip.is_link_local() && !ip.is_unspecified() && !ip.is_broadcast() && !ip.is_multicast()
}

fn is_docker_bridge_ip(ip: Ipv4Addr) -> bool {
    let o = ip.octets();
    o[0] == 172 && (16..=31).contains(&o[1])
}

/// Parse host and port from a simple http(s)://host:port URL.
fn parse_url_host_port(raw: &str) -> Option<(String, u16)> {
    let s = raw.trim().trim_end_matches('/');
    let rest = s
        .strip_prefix("http://")
        .or_else(|| s.strip_prefix("https://"))?;
    let host_port = rest.split('/').next()?;
    if let Some((h, p)) = host_port.rsplit_once(':') {
        let port = p.parse::<u16>().ok()?;
        Some((h.to_string(), port))
    } else {
        let port = if s.starts_with("https://") { 443 } else { 80 };
        Some((host_port.to_string(), port))
    }
}

/// Quick TCP reachability check to reject Docker-internal fake IPs in `advertise_url`.
fn is_tcp_reachable(host: &str, port: u16, timeout_ms: u64) -> bool {
    let addr = match host.parse::<Ipv4Addr>() {
        Ok(ip) => SocketAddr::V4(SocketAddrV4::new(ip, port)),
        Err(_) => match (host, port).to_socket_addrs().ok().and_then(|mut it| it.next()) {
            Some(a) => a,
            None => return false,
        },
    };
    TcpStream::connect_timeout(&addr, Duration::from_millis(timeout_ms)).is_ok()
}

/// Resolve the best reachable URL for a discovered server, auto-correcting Docker bridge IPs.
fn resolve_best_url(advertise_url: Option<&str>, sender_ip: Ipv4Addr, port: u16) -> String {
    let fallback = format!("http://{}:{}", sender_ip, port);
    let adv = match advertise_url.map(str::trim).filter(|s| !s.is_empty()) {
        Some(a) => a.trim_end_matches('/'),
        None => return fallback,
    };
    if let Some((host, adv_port)) = parse_url_host_port(adv) {
        if let Ok(adv_ip) = host.parse::<Ipv4Addr>() {
            // Container fake IP guard: Docker bridge 172.16-31.x when sender is on another subnet
            if is_docker_bridge_ip(adv_ip) && !is_docker_bridge_ip(sender_ip) {
                return fallback;
            }
            if adv_ip.is_unspecified() {
                return fallback;
            }
        }
        if is_tcp_reachable(&host, adv_port, 250) {
            return adv.to_string();
        }
    }
    fallback
}

/// Lightweight raw HTTP `GET /api/v1/discover` probe (no external HTTP client crate needed).
fn probe_http_discover(ip: Ipv4Addr, port: u16, connect_ms: u64) -> Option<DiscoveredServer> {
    let t0 = Instant::now();
    let addr = SocketAddr::V4(SocketAddrV4::new(ip, port));
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_millis(connect_ms)).ok()?;
    let _ = stream.set_read_timeout(Some(Duration::from_millis(450)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(300)));

    let req = format!(
        "GET /api/v1/discover HTTP/1.1\r\nHost: {}:{}\r\nAccept: application/json\r\nConnection: close\r\n\r\n",
        ip, port
    );
    stream.write_all(req.as_bytes()).ok()?;

    let mut buf = Vec::with_capacity(2048);
    let mut chunk = [0u8; 1024];
    loop {
        match stream.read(&mut chunk) {
            Ok(0) => break,
            Ok(n) => {
                buf.extend_from_slice(&chunk[..n]);
                if buf.len() >= 8192 {
                    break;
                }
            }
            Err(_) => break,
        }
    }
    let text = String::from_utf8_lossy(&buf);
    let (head, body) = text.split_once("\r\n\r\n")?;
    let status_line = head.lines().next().unwrap_or("");
    if !status_line.contains(" 200 ") {
        return None;
    }
    // Handle chunked or plain JSON body robustly by extracting the JSON object slice
    let json_start = body.find('{')?;
    let json_end = body.rfind('}')?;
    if json_end < json_start {
        return None;
    }
    let wire: WireDiscoverPayload = serde_json::from_str(&body[json_start..=json_end]).ok()?;
    if wire.service.as_deref() != Some("AVera") {
        return None;
    }
    let actual_port = wire.port.unwrap_or(port);
    let sid = wire
        .server_id
        .clone()
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| format!("{}:{}", ip, actual_port));
    let url = resolve_best_url(wire.advertise_url.as_deref(), ip, actual_port);
    Some(DiscoveredServer {
        service: "AVera".to_string(),
        server_id: sid,
        server_name: wire
            .server_name
            .filter(|s| !s.trim().is_empty())
            .unwrap_or_else(|| "AVera Server".to_string()),
        version: wire.version.unwrap_or_default(),
        port: actual_port,
        url,
        sender_ip: ip.to_string(),
        advertise_url: wire.advertise_url.filter(|s| !s.trim().is_empty()),
        wan_url: wire.wan_url.filter(|s| !s.trim().is_empty()),
        sandbox_mode: wire.sandbox_mode.unwrap_or(false),
        setup_required: wire.setup_required.unwrap_or(false),
        via: "http-subnet".to_string(),
        latency_ms: t0.elapsed().as_millis() as u64,
    })
}

/// Run Emby-grade LAN auto-discovery:
/// 1) 3-round staggered UDP 8781 broadcast (`0ms / 300ms / 800ms`) across LAN + loopback
/// 2) Bounded parallel `/24` HTTP `:8780/api/v1/discover` fallback if UDP found none or `force_subnet` is true.
pub fn discover_lan_servers(force_subnet: bool, total_timeout_ms: u64) -> Vec<DiscoveredServer> {
    let local_ips = detect_local_ipv4s();
    let mut by_id: HashMap<String, DiscoveredServer> = HashMap::new();

    // --- Channel 1: Staggered UDP 8781 broadcast ---
    if let Ok(sock) = UdpSocket::bind("0.0.0.0:0") {
        let _ = sock.set_broadcast(true);
        let _ = sock.set_read_timeout(Some(Duration::from_millis(60)));

        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| format!("{:x}", d.as_nanos() & 0xffff_ffff))
            .unwrap_or_else(|_| "avera".to_string());
        let probe_bytes = format!(r#"{{"magic":"{}","nonce":"{}"}}"#, DISCOVERY_MAGIC, nonce).into_bytes();

        // Build broadcast targets: global 255.255.255.255 + each local /24 directed broadcast + loopback
        let mut targets: Vec<SocketAddrV4> = vec![
            SocketAddrV4::new(Ipv4Addr::BROADCAST, DISCOVERY_UDP_PORT),
            SocketAddrV4::new(Ipv4Addr::LOCALHOST, DISCOVERY_UDP_PORT),
        ];
        for ip in &local_ips {
            let o = ip.octets();
            let bcast = Ipv4Addr::new(o[0], o[1], o[2], 255);
            let sa = SocketAddrV4::new(bcast, DISCOVERY_UDP_PORT);
            if !targets.contains(&sa) {
                targets.push(sa);
            }
        }

        let start = Instant::now();
        let rounds_ms = [0u64, 300u64, 800u64];
        let mut next_round = 0usize;
        let udp_budget = Duration::from_millis(total_timeout_ms.clamp(600, 3000));
        let mut recv_buf = [0u8; 4096];

        while start.elapsed() < udp_budget {
            if next_round < rounds_ms.len() && start.elapsed().as_millis() as u64 >= rounds_ms[next_round] {
                for t in &targets {
                    let _ = sock.send_to(&probe_bytes, t);
                }
                next_round += 1;
            }
            match sock.recv_from(&mut recv_buf) {
                Ok((n, SocketAddr::V4(sender))) => {
                    let latency = start.elapsed().as_millis() as u64;
                    if let Ok(wire) = serde_json::from_slice::<WireDiscoverPayload>(&recv_buf[..n]) {
                        if wire.service.as_deref() != Some("AVera") {
                            continue;
                        }
                        let sender_ip = *sender.ip();
                        let port = wire.port.unwrap_or(DEFAULT_HTTP_PORT);
                        let sid = wire
                            .server_id
                            .clone()
                            .filter(|s| !s.trim().is_empty())
                            .unwrap_or_else(|| format!("{}:{}", sender_ip, port));
                        let url = resolve_best_url(wire.advertise_url.as_deref(), sender_ip, port);
                        let candidate = DiscoveredServer {
                            service: "AVera".to_string(),
                            server_id: sid.clone(),
                            server_name: wire
                                .server_name
                                .filter(|s| !s.trim().is_empty())
                                .unwrap_or_else(|| "AVera Server".to_string()),
                            version: wire.version.unwrap_or_default(),
                            port,
                            url,
                            sender_ip: sender_ip.to_string(),
                            advertise_url: wire.advertise_url.filter(|s| !s.trim().is_empty()),
                            wan_url: wire.wan_url.filter(|s| !s.trim().is_empty()),
                            sandbox_mode: wire.sandbox_mode.unwrap_or(false),
                            setup_required: wire.setup_required.unwrap_or(false),
                            via: "udp".to_string(),
                            latency_ms: latency,
                        };
                        // Prefer non-loopback LAN IP over loopback for the same server_id
                        let should_replace = match by_id.get(&sid) {
                            None => true,
                            Some(existing) => existing.sender_ip == "127.0.0.1" && candidate.sender_ip != "127.0.0.1",
                        };
                        if should_replace {
                            by_id.insert(sid, candidate);
                        }
                    }
                }
                Ok(_) => {}
                Err(_) => {}
            }
        }
    }

    // --- Channel 2: /24 Subnet Concurrent HTTP :8780/api/v1/discover Fallback ---
    if by_id.is_empty() || force_subnet {
        let mut seen_ips: HashSet<Ipv4Addr> = HashSet::new();
        let mut queue: Vec<Ipv4Addr> = Vec::new();
        // Always include localhost first (instant hit for local sandbox/server)
        if seen_ips.insert(Ipv4Addr::LOCALHOST) {
            queue.push(Ipv4Addr::LOCALHOST);
        }
        // Include primary local /24 subnet(s) (cap at 2 subnets to keep scan fast)
        for local in local_ips.iter().take(2) {
            let o = local.octets();
            if seen_ips.insert(*local) {
                queue.push(*local);
            }
            for host in 1u8..=254u8 {
                let ip = Ipv4Addr::new(o[0], o[1], o[2], host);
                if seen_ips.insert(ip) {
                    queue.push(ip);
                }
            }
        }

        let work = Arc::new(Mutex::new(queue));
        let found = Arc::new(Mutex::new(Vec::<DiscoveredServer>::new()));
        let workers = 32usize;
        let mut handles = Vec::with_capacity(workers);

        for _ in 0..workers {
            let w_ref = Arc::clone(&work);
            let f_ref = Arc::clone(&found);
            handles.push(thread::spawn(move || loop {
                let next_ip = {
                    let mut guard = match w_ref.lock() {
                        Ok(g) => g,
                        Err(_) => return,
                    };
                    if guard.is_empty() {
                        None
                    } else {
                        Some(guard.remove(0))
                    }
                };
                let Some(ip) = next_ip else { break };
                let timeout_ms = if ip.is_loopback() { 350 } else { 240 };
                if let Some(srv) = probe_http_discover(ip, DEFAULT_HTTP_PORT, timeout_ms) {
                    if let Ok(mut out) = f_ref.lock() {
                        out.push(srv);
                    }
                }
            }));
        }

        for h in handles {
            let _ = h.join();
        }

        if let Ok(list) = found.lock() {
            for srv in list.iter() {
                let should_insert = match by_id.get(&srv.server_id) {
                    None => true,
                    Some(existing) => existing.sender_ip == "127.0.0.1" && srv.sender_ip != "127.0.0.1",
                };
                if should_insert {
                    by_id.insert(srv.server_id.clone(), srv.clone());
                }
            }
        };
    }

    let mut out: Vec<DiscoveredServer> = by_id.into_values().collect();
    out.sort_by_key(|s| (s.latency_ms, s.server_name.clone()));
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn docker_bridge_ip_autocorrects_to_sender() {
        let sender = Ipv4Addr::new(192, 168, 1, 50);
        let url = resolve_best_url(Some("http://172.17.0.2:8780"), sender, 8780);
        assert_eq!(url, "http://192.168.1.50:8780");
    }

    #[test]
    fn parse_host_port_handles_explicit_and_default_ports() {
        assert_eq!(parse_url_host_port("http://192.168.1.10:8780/"), Some(("192.168.1.10".into(), 8780)));
        assert_eq!(parse_url_host_port("https://avera.example.com"), Some(("avera.example.com".into(), 443)));
    }
}

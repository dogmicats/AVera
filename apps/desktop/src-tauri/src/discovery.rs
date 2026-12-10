//! Emby-Grade Zero-Config LAN Auto-Discovery (DESIGN_CLIENTS_PARITY.md §4.3.1).
//!
//! Two complementary native channels running in parallel (zero extra crate dependencies):
//!   1. Per-interface UDP 8781 broadcast (`AVERA_DISCOVER_V1`) with staggered rounds:
//!      binds a dedicated UDP socket to EACH local IPv4 interface so Windows TUN/VPN
//!      adapters (sing-box / Clash / WSL / Hyper-V) cannot hijack broadcasts away from
//!      the real physical Ethernet / Wi-Fi LAN NIC.
//!   2. Fast bounded-concurrency `/24` subnet HTTP `GET :8780/api/v1/discover` sweep
//!      prioritizing real physical LAN subnets (`192.168.*` > `10.*` > `172.16-31.*`),
//!      running in parallel with UDP so Docker default `bridge` NAS containers and
//!      multicast-blocking routers are discovered automatically within ~1s even when
//!      a local server is also running on the same PC.
//!
//! Includes container fake-IP auto-correction (uses sender IP + port when `advertise_url`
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

/// Priority rank for LAN IPv4 addresses (lower = more likely to be a real physical LAN NIC).
/// 0: 192.168.x.x (home/office Wi-Fi & Ethernet)
/// 1: 10.x.x.x (LAN / mesh VPN)
/// 2: 127.x.x.x (loopback)
/// 3: 172.16..31.x.x (Docker / WSL / Hyper-V / TUN virtual adapters)
/// 4: other
fn lan_ip_priority(ip: Ipv4Addr) -> u8 {
    let o = ip.octets();
    if o[0] == 192 && o[1] == 168 {
        0
    } else if o[0] == 10 {
        1
    } else if ip.is_loopback() {
        2
    } else if is_docker_bridge_ip(ip) {
        3
    } else {
        4
    }
}

/// Detect ALL local non-loopback, non-link-local IPv4 addresses and sort physical LANs first.
fn detect_local_ipv4s() -> Vec<Ipv4Addr> {
    let mut found: Vec<Ipv4Addr> = Vec::new();

    // 1. Hostname resolution enumerates ALL active NICs on Windows/macOS/Linux
    //    (crucial when a TUN proxy adapter captures the default route!).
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

    // 2. Routing table probes across common RFC1918 ranges as a secondary source
    let targets = [
        ("192.168.1.1", 80u16),
        ("192.168.0.1", 80u16),
        ("10.255.255.255", 1u16),
        ("192.0.2.1", 80u16),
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

    // Sort physical 192.168.x.x NICs first, virtual 172.16-31.x.x TUN/Docker/WSL last
    found.sort_by_key(|ip| (lan_ip_priority(*ip), *ip));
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

/// Decide whether `candidate` has a better LAN address than `existing` for the same `server_id`.
fn should_replace_candidate(existing: &DiscoveredServer, candidate: &DiscoveredServer) -> bool {
    let existing_ip = existing
        .url
        .as_str()
        .pipe_parse_ip()
        .or_else(|| existing.sender_ip.parse::<Ipv4Addr>().ok());
    let cand_ip = candidate
        .url
        .as_str()
        .pipe_parse_ip()
        .or_else(|| candidate.sender_ip.parse::<Ipv4Addr>().ok());
    match (existing_ip, cand_ip) {
        (Some(e), Some(c)) => {
            let pe = lan_ip_priority(e);
            let pc = lan_ip_priority(c);
            pc < pe || (pc == pe && candidate.latency_ms < existing.latency_ms)
        }
        _ => false,
    }
}

trait StrIpExt {
    fn pipe_parse_ip(&self) -> Option<Ipv4Addr>;
}
impl StrIpExt for str {
    fn pipe_parse_ip(&self) -> Option<Ipv4Addr> {
        let (h, _) = parse_url_host_port(self)?;
        h.parse::<Ipv4Addr>().ok()
    }
}

/// Lightweight raw HTTP `GET /api/v1/discover` probe (no external HTTP client crate needed).
fn probe_http_discover(ip: Ipv4Addr, port: u16, connect_ms: u64) -> Option<DiscoveredServer> {
    let t0 = Instant::now();
    let addr = SocketAddr::V4(SocketAddrV4::new(ip, port));
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_millis(connect_ms)).ok()?;
    let _ = stream.set_read_timeout(Some(Duration::from_millis(450)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(250)));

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

/// Channel 1: Per-interface staggered UDP 8781 broadcast (`0ms / 280ms / 700ms`).
fn run_udp_discovery(local_ips: &[Ipv4Addr], total_timeout_ms: u64) -> Vec<DiscoveredServer> {
    let nonce = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| format!("{:x}", d.as_nanos() & 0xffff_ffff))
        .unwrap_or_else(|_| "avera".to_string());
    let probe_bytes = format!(r#"{{"magic":"{}","nonce":"{}"}}"#, DISCOVERY_MAGIC, nonce).into_bytes();

    // Bind one socket per local IPv4 interface + one wildcard socket for loopback.
    // On Windows with TUN VPN/proxy adapters (e.g. sing-box/Clash), binding 0.0.0.0 alone
    // routes 255.255.255.255 exclusively to the TUN interface and never reaches physical Ethernet/Wi-Fi.
    let mut sockets: Vec<(UdpSocket, Vec<SocketAddrV4>)> = Vec::new();
    for ip in local_ips {
        if let Ok(sock) = UdpSocket::bind(SocketAddrV4::new(*ip, 0)) {
            let _ = sock.set_broadcast(true);
            let _ = sock.set_read_timeout(Some(Duration::from_millis(25)));
            let o = ip.octets();
            let directed = SocketAddrV4::new(Ipv4Addr::new(o[0], o[1], o[2], 255), DISCOVERY_UDP_PORT);
            let global = SocketAddrV4::new(Ipv4Addr::BROADCAST, DISCOVERY_UDP_PORT);
            sockets.push((sock, vec![directed, global]));
        }
    }
    if let Ok(sock) = UdpSocket::bind("0.0.0.0:0") {
        let _ = sock.set_broadcast(true);
        let _ = sock.set_read_timeout(Some(Duration::from_millis(25)));
        sockets.push((
            sock,
            vec![
                SocketAddrV4::new(Ipv4Addr::LOCALHOST, DISCOVERY_UDP_PORT),
                SocketAddrV4::new(Ipv4Addr::BROADCAST, DISCOVERY_UDP_PORT),
            ],
        ));
    }

    let mut out: Vec<DiscoveredServer> = Vec::new();
    let start = Instant::now();
    let rounds_ms = [0u64, 280u64, 700u64];
    let mut next_round = 0usize;
    let udp_budget = Duration::from_millis(total_timeout_ms.clamp(600, 2200));
    let mut recv_buf = [0u8; 4096];

    while start.elapsed() < udp_budget {
        if next_round < rounds_ms.len() && start.elapsed().as_millis() as u64 >= rounds_ms[next_round] {
            for (sock, targets) in &sockets {
                for t in targets {
                    let _ = sock.send_to(&probe_bytes, t);
                }
            }
            next_round += 1;
        }
        let mut got_any = false;
        for (sock, _) in &sockets {
            while let Ok((n, SocketAddr::V4(sender))) = sock.recv_from(&mut recv_buf) {
                got_any = true;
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
                    let mut resolved_sender = sender_ip;
                    let mut url = resolve_best_url(wire.advertise_url.as_deref(), sender_ip, port);
                    // Verify the resolved URL is actually TCP-reachable so TUN/virtual IPs (e.g. 172.18.0.1)
                    // on a localhost-bound server auto-heal to 127.0.0.1 instead of yielding a dead card.
                    let reachable = parse_url_host_port(&url)
                        .map(|(h, p)| is_tcp_reachable(&h, p, 220))
                        .unwrap_or(false);
                    if !reachable {
                        if (local_ips.contains(&sender_ip) || is_docker_bridge_ip(sender_ip))
                            && is_tcp_reachable("127.0.0.1", port, 220)
                        {
                            resolved_sender = Ipv4Addr::LOCALHOST;
                            url = format!("http://127.0.0.1:{}", port);
                        } else {
                            continue;
                        }
                    }
                    out.push(DiscoveredServer {
                        service: "AVera".to_string(),
                        server_id: sid,
                        server_name: wire
                            .server_name
                            .filter(|s| !s.trim().is_empty())
                            .unwrap_or_else(|| "AVera Server".to_string()),
                        version: wire.version.unwrap_or_default(),
                        port,
                        url,
                        sender_ip: resolved_sender.to_string(),
                        advertise_url: wire.advertise_url.filter(|s| !s.trim().is_empty()),
                        wan_url: wire.wan_url.filter(|s| !s.trim().is_empty()),
                        sandbox_mode: wire.sandbox_mode.unwrap_or(false),
                        setup_required: wire.setup_required.unwrap_or(false),
                        via: "udp".to_string(),
                        latency_ms: latency,
                    });
                }
            }
        }
        if !got_any {
            thread::sleep(Duration::from_millis(15));
        }
    }
    out
}

/// Channel 2: Fast parallel `/24` HTTP `:8780/api/v1/discover` sweep over prioritized physical LAN subnets.
fn run_subnet_http_discovery(local_ips: &[Ipv4Addr], force_subnet: bool) -> Vec<DiscoveredServer> {
    let mut seen_ips: HashSet<Ipv4Addr> = HashSet::new();
    let mut queue: Vec<Ipv4Addr> = Vec::new();

    if seen_ips.insert(Ipv4Addr::LOCALHOST) {
        queue.push(Ipv4Addr::LOCALHOST);
    }

    // Choose subnets to sweep:
    // - Quick scan: ONLY physical 192.168.x.0/24 subnets (up to 2) so VPN/TUN adapters (10.x/172.x)
    //   never add seconds of dead timeouts; falls back to top 1 subnet if no 192.168 NIC exists.
    // - Expanded scan (`force_subnet`): up to 4 subnets including 10.x and 172.x.
    let mut selected_prefixes: Vec<[u8; 3]> = Vec::new();
    let max_subnets = if force_subnet { 4 } else { 2 };
    let has_192 = local_ips.iter().any(|ip| lan_ip_priority(*ip) == 0);
    for ip in local_ips {
        let prio = lan_ip_priority(*ip);
        if !force_subnet && has_192 && prio > 0 {
            continue;
        }
        if !force_subnet && prio >= 3 && !selected_prefixes.is_empty() {
            continue;
        }
        let o = ip.octets();
        let pfx = [o[0], o[1], o[2]];
        if !selected_prefixes.contains(&pfx) {
            selected_prefixes.push(pfx);
            if selected_prefixes.len() >= max_subnets {
                break;
            }
        }
    }

    for pfx in selected_prefixes {
        for host in 1u8..=254u8 {
            let ip = Ipv4Addr::new(pfx[0], pfx[1], pfx[2], host);
            if seen_ips.insert(ip) {
                queue.push(ip);
            }
        }
    }

    let work = Arc::new(Mutex::new(queue));
    let found = Arc::new(Mutex::new(Vec::<DiscoveredServer>::new()));
    let workers = if force_subnet { 128usize } else { 128usize };
    let connect_timeout = if force_subnet { 200u64 } else { 150u64 };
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
                guard.pop()
            };
            let Some(ip) = next_ip else { break };
            let timeout_ms = if ip.is_loopback() { 300 } else { connect_timeout };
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

    found.lock().map(|g| g.clone()).unwrap_or_default()
}

/// Run Emby-grade LAN auto-discovery (Per-Interface UDP + Physical LAN `/24` HTTP in parallel).
pub fn discover_lan_servers(force_subnet: bool, total_timeout_ms: u64) -> Vec<DiscoveredServer> {
    let local_ips = detect_local_ipv4s();
    let ips_for_udp = local_ips.clone();
    let ips_for_http = local_ips.clone();

    let udp_handle = thread::spawn(move || run_udp_discovery(&ips_for_udp, total_timeout_ms));
    let http_handle = thread::spawn(move || run_subnet_http_discovery(&ips_for_http, force_subnet));

    let udp_hits = udp_handle.join().unwrap_or_default();
    let http_hits = http_handle.join().unwrap_or_default();

    let mut by_id: HashMap<String, DiscoveredServer> = HashMap::new();
    for srv in udp_hits.into_iter().chain(http_hits.into_iter()) {
        let should_insert = match by_id.get(&srv.server_id) {
            None => true,
            Some(existing) => should_replace_candidate(existing, &srv),
        };
        if should_insert {
            by_id.insert(srv.server_id.clone(), srv);
        }
    }

    let mut out: Vec<DiscoveredServer> = by_id.into_values().collect();
    out.sort_by_key(|s| {
        let prio = s
            .url
            .as_str()
            .pipe_parse_ip()
            .map(lan_ip_priority)
            .unwrap_or(4);
        (prio, s.latency_ms, s.server_name.clone())
    });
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

    #[test]
    fn physical_lan_outweighs_virtual_tun_and_docker_ips() {
        assert!(lan_ip_priority(Ipv4Addr::new(192, 168, 1, 20)) < lan_ip_priority(Ipv4Addr::new(10, 0, 0, 5)));
        assert!(lan_ip_priority(Ipv4Addr::new(10, 0, 0, 5)) < lan_ip_priority(Ipv4Addr::new(172, 18, 0, 1)));
        assert!(lan_ip_priority(Ipv4Addr::new(127, 0, 0, 1)) < lan_ip_priority(Ipv4Addr::new(172, 18, 0, 1)));
    }

    #[test]
    fn candidate_dedupe_prefers_physical_lan_over_tun_adapter() {
        let tun = DiscoveredServer {
            service: "AVera".into(),
            server_id: "srv-1".into(),
            server_name: "Demo".into(),
            version: "0.4.0".into(),
            port: 8780,
            url: "http://172.18.0.1:8780".into(),
            sender_ip: "172.18.0.1".into(),
            advertise_url: None,
            wan_url: None,
            sandbox_mode: false,
            setup_required: false,
            via: "udp".into(),
            latency_ms: 4,
        };
        let lan = DiscoveredServer {
            url: "http://192.168.1.20:8780".into(),
            sender_ip: "192.168.1.20".into(),
            latency_ms: 8,
            ..tun.clone()
        };
        assert!(should_replace_candidate(&tun, &lan));
        assert!(!should_replace_candidate(&lan, &tun));
    }
}

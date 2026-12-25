//! Native Rust HTTP/1.1 client for Tauri 2 Desktop (zero extra crates).
//!
//! Why: Windows Edge WebView2 (v130+/v142+) enforces `LocalNetworkAccessChecks` /
//! `PrivateNetworkAccess` that can block `http://tauri.localhost` from calling `fetch()`
//! or loading `<img>` from `http://127.0.0.1:*` and `http://192.168.*.*` LAN servers.
//! Routing `http://` LAN/loopback requests through native OS sockets via Rust makes
//! Desktop 100% immune to WebView2 LNA/PNA, CORS preflight bugs, and system-proxy hijacking.

use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream, ToSocketAddrs};
use std::time::Duration;

#[derive(Debug, Deserialize)]
pub struct NativeHttpRequest {
    pub url: String,
    pub method: String,
    #[serde(default)]
    pub headers: HashMap<String, String>,
    pub body: Option<String>,
    pub timeout_ms: Option<u64>,
}

#[derive(Debug, Serialize)]
pub struct NativeHttpResponse {
    pub ok: bool,
    pub status: u16,
    pub headers: HashMap<String, String>,
    pub body: String,
    pub error: Option<String>,
}

pub struct RawHttpBinaryResponse {
    pub status: u16,
    pub content_type: String,
    pub headers: HashMap<String, String>,
    pub body: Vec<u8>,
}

fn parse_http_url(raw: &str) -> Result<(String, u16, String), String> {
    let trimmed = raw.trim();
    let rest = trimmed
        .strip_prefix("http://")
        .ok_or_else(|| "Only http:// URLs are handled by native socket transport".to_string())?;
    let (authority, path) = match rest.find('/') {
        Some(idx) => (&rest[..idx], &rest[idx..]),
        None => (rest, "/"),
    };
    let (host, port) = if let Some((h, p)) = authority.rsplit_once(':') {
        let port = p
            .parse::<u16>()
            .map_err(|_| format!("Invalid port in URL: {}", raw))?;
        (h.to_string(), port)
    } else {
        (authority.to_string(), 80u16)
    };
    if host.is_empty() {
        return Err("Empty host in URL".to_string());
    }
    Ok((host, port, path.to_string()))
}

fn decode_chunked(raw: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(raw.len());
    let mut pos = 0usize;
    while pos < raw.len() {
        // Find CRLF ending the hex chunk size line
        let line_end = match raw[pos..].windows(2).position(|w| w == b"\r\n") {
            Some(off) => pos + off,
            None => break,
        };
        let size_str = String::from_utf8_lossy(&raw[pos..line_end]);
        let hex_part = size_str.split(';').next().unwrap_or("").trim();
        let chunk_len = match usize::from_str_radix(hex_part, 16) {
            Ok(n) => n,
            Err(_) => break,
        };
        pos = line_end + 2;
        if chunk_len == 0 {
            break;
        }
        let end = (pos + chunk_len).min(raw.len());
        out.extend_from_slice(&raw[pos..end]);
        pos = end;
        if pos + 2 <= raw.len() && &raw[pos..pos + 2] == b"\r\n" {
            pos += 2;
        }
    }
    out
}

pub fn execute_http_binary(
    url: &str,
    method: &str,
    extra_headers: &HashMap<String, String>,
    body_bytes: Option<&[u8]>,
    timeout_ms: u64,
    max_body_bytes: usize,
) -> Result<RawHttpBinaryResponse, String> {
    let (host, port, path) = parse_http_url(url)?;
    let addrs: Vec<SocketAddr> = (host.as_str(), port)
        .to_socket_addrs()
        .map_err(|e| format!("无法解析服务器地址 {}: {}", host, e))?
        .collect();
    if addrs.is_empty() {
        return Err(format!("无法解析服务器地址 {}", host));
    }

    let connect_timeout = Duration::from_millis(timeout_ms.clamp(800, 10000).min(4000));
    let mut stream_opt = None;
    let mut last_err = String::new();
    for addr in addrs {
        match TcpStream::connect_timeout(&addr, connect_timeout) {
            Ok(s) => {
                stream_opt = Some(s);
                break;
            }
            Err(e) => last_err = e.to_string(),
        }
    }
    let mut stream = stream_opt.ok_or_else(|| format!("无法连接到 {}:{} ({})", host, port, last_err))?;
    let io_timeout = Duration::from_millis(timeout_ms.clamp(1000, 120000));
    let _ = stream.set_read_timeout(Some(io_timeout));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(5000)));
    let _ = stream.set_nodelay(true);

    let verb = if method.trim().is_empty() {
        "GET".to_string()
    } else {
        method.trim().to_uppercase()
    };
    if !matches!(
        verb.as_str(),
        "GET" | "HEAD" | "POST" | "PUT" | "PATCH" | "DELETE" | "OPTIONS"
    ) {
        return Err(format!("不支持的 HTTP 方法: {}", verb));
    }
    if host.contains(['\r', '\n', ' ']) || path.contains(['\r', '\n', ' ']) {
        return Err("请求地址包含非法控制字符".to_string());
    }
    let host_header = if port == 80 {
        host.clone()
    } else {
        format!("{}:{}", host, port)
    };

    let mut req_head = format!("{} {} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\n", verb, path, host_header);
    let mut has_accept = false;
    let mut has_content_len = false;
    for (k, v) in extra_headers {
        let kl = k.to_ascii_lowercase();
        if kl == "host" || kl == "connection" || kl == "accept-encoding" {
            continue;
        }
        if kl == "accept" {
            has_accept = true;
        }
        if kl == "content-length" {
            has_content_len = true;
        }
        // Guard against CRLF header injection
        let safe_k = k.replace(['\r', '\n'], "");
        let safe_v = v.replace(['\r', '\n'], "");
        req_head.push_str(&format!("{}: {}\r\n", safe_k, safe_v));
    }
    if !has_accept {
        req_head.push_str("Accept: */*\r\n");
    }
    req_head.push_str("Accept-Encoding: identity\r\n");
    if let Some(b) = body_bytes {
        if !has_content_len {
            req_head.push_str(&format!("Content-Length: {}\r\n", b.len()));
        }
    }
    req_head.push_str("\r\n");

    stream
        .write_all(req_head.as_bytes())
        .map_err(|e| format!("发送请求头失败: {}", e))?;
    if let Some(b) = body_bytes {
        if !b.is_empty() {
            stream
                .write_all(b)
                .map_err(|e| format!("发送请求体失败: {}", e))?;
        }
    }
    let _ = stream.flush();

    let mut raw = Vec::with_capacity(8192);
    let mut buf = [0u8; 8192];
    loop {
        match stream.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                raw.extend_from_slice(&buf[..n]);
                if raw.len() > max_body_bytes {
                    break;
                }
            }
            Err(e) => {
                return Err(format!("读取服务器响应超时或中断: {}", e));
            }
        }
    }

    let split_idx = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .ok_or_else(|| "服务器返回了无效的 HTTP 响应".to_string())?;
    let head_str = String::from_utf8_lossy(&raw[..split_idx]);
    let raw_body = &raw[split_idx + 4..];

    let mut lines = head_str.lines();
    let status_line = lines.next().unwrap_or("");
    let status: u16 = status_line
        .split_whitespace()
        .nth(1)
        .and_then(|s| s.parse::<u16>().ok())
        .unwrap_or(502);

    let mut resp_headers = HashMap::new();
    let mut is_chunked = false;
    let mut content_type = String::from("application/octet-stream");
    for line in lines {
        if let Some((k, v)) = line.split_once(':') {
            let kl = k.trim().to_ascii_lowercase();
            let val = v.trim().to_string();
            if kl == "transfer-encoding" && val.to_ascii_lowercase().contains("chunked") {
                is_chunked = true;
            }
            if kl == "content-type" {
                content_type = val.clone();
            }
            resp_headers.insert(kl, val);
        }
    }

    let decoded_body = if is_chunked {
        decode_chunked(raw_body)
    } else {
        raw_body.to_vec()
    };

    Ok(RawHttpBinaryResponse {
        status,
        content_type,
        headers: resp_headers,
        body: decoded_body,
    })
}

pub fn execute_http_text(req: NativeHttpRequest) -> NativeHttpResponse {
    let body_bytes = req.body.as_deref().map(|s| s.as_bytes());
    let timeout = req.timeout_ms.unwrap_or(15000);
    match execute_http_binary(&req.url, &req.method, &req.headers, body_bytes, timeout, 16 * 1024 * 1024) {
        Ok(resp) => NativeHttpResponse {
            ok: (200..300).contains(&resp.status),
            status: resp.status,
            headers: resp.headers,
            body: String::from_utf8_lossy(&resp.body).into_owned(),
            error: None,
        },
        Err(err) => NativeHttpResponse {
            ok: false,
            status: 0,
            headers: HashMap::new(),
            body: String::new(),
            error: Some(err),
        },
    }
}

/// Simple percent-decoder for `avera-media://localhost/p?url=...` query parameter.
pub fn percent_decode(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let (Some(h), Some(l)) = (hex_val(bytes[i + 1]), hex_val(bytes[i + 2])) {
                out.push((h << 4) | l);
                i += 3;
                continue;
            }
        }
        if bytes[i] == b'+' {
            out.push(b' ');
        } else {
            out.push(bytes[i]);
        }
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn hex_val(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chunked_decoder_handles_multi_chunk_json() {
        let raw = b"a\r\n{\"ok\":true\r\n1\r\n}\r\n0\r\n\r\n";
        assert_eq!(String::from_utf8(decode_chunked(raw)).unwrap(), "{\"ok\":true}");
    }

    #[test]
    fn percent_decode_restores_url() {
        assert_eq!(
            percent_decode("http%3A%2F%2F127.0.0.1%3A8780%2Fimg%3Fb%3Dabc"),
            "http://127.0.0.1:8780/img?b=abc"
        );
    }
}

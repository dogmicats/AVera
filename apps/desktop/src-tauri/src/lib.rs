//! AVera Desktop (Tauri 2) Native Backend:
//! - OS Keyring (`avera_keyring_{get,set,delete}`) -> Windows Credential Manager / macOS Keychain
//! - Embedded Native `libmpv` Zero-Transcode Playback (`avera_mpv_*`)
//! - Frameless Window Controls, Always-On-Top Mini Window & Pure Mute+Minimize Boss Key
//! - LAN SMB Direct-Play Probe & External Player Escape Hatch

mod discovery;
mod http_client;
mod mpv_engine;

use discovery::{discover_lan_servers, DiscoveredServer};
use http_client::{execute_http_binary, execute_http_text, percent_decode, NativeHttpRequest, NativeHttpResponse};
use mpv_engine::{MpvController, MpvLoadPayload, MpvLoadResult, NativeMpvInfo, NativeMpvState};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::process::Command;
use tauri::{Manager, State, Window};

struct AppState {
    mpv: MpvController,
}

/// Explicit companion for the Windows server launched with Shift. Do not reuse
/// the regular WebView profile, look up its sign-in, or auto-connect to a NAS.
fn parallel_preview() -> bool {
    cfg!(target_os = "windows") && std::env::args_os().skip(1).any(|arg| arg == "--isolated")
}

const PREVIEW_INIT: &str = r#"
if (window.location.hostname === 'tauri.localhost') {
    const base = 'http://127.0.0.4:8780';
    localStorage.setItem('avera.web.transport.v2', JSON.stringify({
        mode: 'direct', serverBase: base, userBase: base,
        wanBase: '', serverId: '', rememberSession: false
    }));
    document.addEventListener('DOMContentLoaded', () => {
        document.title = 'AVera · 并排体验';
    }, { once: true });
}
"#;

/* =========================================================================
 * 1. OS Keyring (`avera_keyring_{get,set,delete}`)
 * ========================================================================= */

const KEYRING_SERVICE_PREFIX: &str = "io.github.dogmicats.avera";

fn pinned_keyring_service(requested: &str) -> String {
    let trimmed = requested.trim();
    if trimmed == KEYRING_SERVICE_PREFIX
        || trimmed.starts_with("io.github.dogmicats.avera.")
        || trimmed.starts_with("io.github.dogmicats.avera:")
    {
        trimmed.to_string()
    } else {
        KEYRING_SERVICE_PREFIX.to_string()
    }
}

#[tauri::command]
fn avera_keyring_get(service: String, account: String) -> Option<String> {
    if parallel_preview() {
        return None;
    }
    let svc = pinned_keyring_service(&service);
    let entry = keyring::Entry::new(&svc, &account).ok()?;
    entry.get_password().ok()
}

#[tauri::command]
fn avera_keyring_set(service: String, account: String, token: String) -> bool {
    if parallel_preview() {
        return false;
    }
    let svc = pinned_keyring_service(&service);
    match keyring::Entry::new(&svc, &account) {
        Ok(entry) => entry.set_password(&token).is_ok(),
        Err(_) => false,
    }
}

#[tauri::command]
fn avera_keyring_delete(service: String, account: String) -> bool {
    if parallel_preview() {
        return false;
    }
    let svc = pinned_keyring_service(&service);
    match keyring::Entry::new(&svc, &account) {
        Ok(entry) => entry.delete_credential().is_ok(),
        Err(_) => false,
    }
}

/* =========================================================================
 * 2. Frameless Window Controls & Pure Mute+Minimize Boss Key
 * ========================================================================= */

#[tauri::command]
fn avera_window_minimize(window: Window) -> bool {
    window.minimize().is_ok()
}

#[tauri::command]
fn avera_window_toggle_maximize(window: Window) -> bool {
    if window.is_maximized().unwrap_or(false) {
        window.unmaximize().is_ok()
    } else {
        window.maximize().is_ok()
    }
}

#[tauri::command]
fn avera_window_close(window: Window, state: State<'_, AppState>) -> bool {
    state.mpv.stop();
    window.close().is_ok()
}

#[tauri::command]
fn avera_window_start_dragging(window: Window) -> bool {
    window.start_dragging().is_ok()
}

#[tauri::command]
fn avera_window_set_always_on_top(window: Window, on: bool) -> bool {
    window.set_always_on_top(on).is_ok()
}

/// Pure Boss Key: instant mute + pause + minimize (NO fake calculator/table disguise)
#[tauri::command]
fn avera_boss_hide(window: Window, state: State<'_, AppState>) -> bool {
    let _ = state.mpv.command("mute", Some(serde_json::json!(true)));
    let _ = state.mpv.command("pause", Some(serde_json::json!(true)));
    window.minimize().is_ok()
}

/* =========================================================================
 * 3. Native Embedded `libmpv` Zero-Transcode Engine
 * ========================================================================= */

#[tauri::command]
fn avera_mpv_info(state: State<'_, AppState>) -> NativeMpvInfo {
    state.mpv.info()
}

#[tauri::command]
fn avera_mpv_load(payload: MpvLoadPayload, state: State<'_, AppState>) -> MpvLoadResult {
    state.mpv.load(payload)
}

#[tauri::command]
fn avera_mpv_command(
    action: String,
    value: Option<serde_json::Value>,
    state: State<'_, AppState>,
) -> bool {
    state.mpv.command(&action, value)
}

#[tauri::command]
fn avera_mpv_state(state: State<'_, AppState>) -> NativeMpvState {
    state.mpv.state()
}

/* =========================================================================
 * 4. LAN SMB Direct-Play Check & External Player Escape Hatch
 * ========================================================================= */

#[tauri::command]
fn avera_check_local_path(path: String) -> bool {
    let trimmed = path.trim();
    if trimmed.is_empty() {
        return false;
    }
    Path::new(trimmed).exists()
}

fn is_safe_external_target(target: &str) -> bool {
    let t = target.trim();
    if t.is_empty() || t.len() > 2048 || t.chars().any(|c| matches!(c, '\r' | '\n' | '\0')) {
        return false;
    }
    let lower = t.to_ascii_lowercase();
    if lower.starts_with("http://") || lower.starts_with("https://") {
        // Reject Windows cmd/shell injection metacharacters in URLs
        return !t.chars().any(|c| matches!(c, '"' | '|' | '<' | '>' | '^' | '`'));
    }
    // Otherwise only allow existing local media/subtitle files (never executables or arbitrary commands)
    let p = Path::new(t);
    if !p.is_file() {
        return false;
    }
    let ext = p.extension().and_then(|e| e.to_str()).unwrap_or("").to_ascii_lowercase();
    matches!(
        ext.as_str(),
        "mp4" | "mkv" | "avi" | "mov" | "wmv" | "ts" | "m2ts" | "webm" | "flv" | "m4v" | "strm" | "srt" | "ass" | "vtt"
    )
}

#[tauri::command]
fn avera_open_external(player: String, target: String) -> bool {
    let t = target.trim();
    if !is_safe_external_target(t) {
        return false;
    }
    #[cfg(target_os = "windows")]
    {
        let candidates: Vec<&str> = match player.as_str() {
            "mpv" => vec!["mpv.exe", "mpv"],
            "potplayer" => vec![
                r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe",
                r"C:\Program Files (x86)\DAUM\PotPlayer\PotPlayerMini.exe",
                "PotPlayerMini64.exe",
            ],
            _ => vec![],
        };
        for bin in candidates {
            if Command::new(bin).arg(t).spawn().is_ok() {
                return true;
            }
        }
        // Never invoke `cmd /C start` (shell metacharacter injection risk).
        let lower = t.to_ascii_lowercase();
        if lower.starts_with("http://") || lower.starts_with("https://") {
            Command::new("rundll32.exe")
                .args(["url.dll,FileProtocolHandler", t])
                .spawn()
                .is_ok()
        } else {
            Command::new("explorer.exe").arg(t).spawn().is_ok()
        }
    }
    #[cfg(target_os = "macos")]
    {
        let app = match player.as_str() {
            "iina" => Some("IINA"),
            "mpv" => Some("mpv"),
            _ => None,
        };
        if let Some(a) = app {
            if Command::new("open").args(["-a", a, t]).spawn().is_ok() {
                return true;
            }
        }
        Command::new("open").arg(t).spawn().is_ok()
    }
    #[cfg(all(not(target_os = "windows"), not(target_os = "macos")))]
    {
        if player == "mpv" && Command::new("mpv").arg(t).spawn().is_ok() {
            return true;
        }
        Command::new("xdg-open").arg(t).spawn().is_ok()
    }
}

#[tauri::command]
async fn avera_lan_discover(
    force_subnet: Option<bool>,
    timeout_ms: Option<u64>,
) -> Vec<DiscoveredServer> {
    if parallel_preview() {
        return Vec::new();
    }
    let subnet = force_subnet.unwrap_or(false);
    let budget = timeout_ms.unwrap_or(900);
    tauri::async_runtime::spawn_blocking(move || discover_lan_servers(subnet, budget))
        .await
        .unwrap_or_default()
}

#[tauri::command]
async fn avera_http_request(payload: NativeHttpRequest) -> NativeHttpResponse {
    if parallel_preview() && !payload.url.starts_with("http://127.0.0.4:8780/") {
        return NativeHttpResponse {
            ok: false,
            status: 0,
            headers: HashMap::new(),
            body: String::new(),
            error: Some("并排体验只连接同一台电脑上的并排服务，请按住 Shift 启动服务器。".into()),
        };
    }
    tauri::async_runtime::spawn_blocking(move || execute_http_text(payload))
        .await
        .unwrap_or_else(|e| NativeHttpResponse {
            ok: false,
            status: 0,
            headers: HashMap::new(),
            body: String::new(),
            error: Some(format!("HTTP task failed: {}", e)),
        })
}

fn collect_mpv_search_dirs(app: &tauri::App) -> Vec<PathBuf> {
    let mut dirs = Vec::new();
    if let Ok(res_dir) = app.path().resource_dir() {
        dirs.push(res_dir.join("resources").join("libmpv"));
        dirs.push(res_dir.join("libmpv"));
        dirs.push(res_dir);
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(parent) = exe.parent() {
            dirs.push(parent.to_path_buf());
            dirs.push(parent.join("resources").join("libmpv"));
            if let Some(gp) = parent.parent() {
                dirs.push(gp.join("resources").join("libmpv"));
            }
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        dirs.push(cwd.join("resources").join("libmpv"));
        dirs.push(cwd.join("src-tauri").join("resources").join("libmpv"));
    }
    dirs
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // Allow Tauri WebView2 (`http://tauri.localhost`) to access user's LAN/loopback AVera servers
    // without Chromium v130+/v142+ LocalNetworkAccessChecks / PrivateNetworkAccess blocking fetch/img/video.
    #[cfg(target_os = "windows")]
    {
        const LNA_FLAGS: &str = "--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests,PrivateNetworkAccessSendPreflights,PrivateNetworkAccessRespectPreflightResults";
        let cur = std::env::var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS").unwrap_or_default();
        if !cur.contains("LocalNetworkAccessChecks") {
            let next = if cur.trim().is_empty() {
                LNA_FLAGS.to_string()
            } else {
                format!("{} {}", cur.trim(), LNA_FLAGS)
            };
            std::env::set_var("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", next);
        }
    }

    let mut ctx = tauri::generate_context!();
    let mut desktop = tauri::Builder::default();
    if parallel_preview() {
        ctx.config_mut().identifier.push_str(".preview");
        desktop = desktop.plugin(
            tauri::plugin::Builder::<tauri::Wry>::new("parallel-preview")
                .js_init_script(PREVIEW_INIT)
                .build(),
        );
    }

    desktop
        .register_asynchronous_uri_scheme_protocol("avera-media", |_ctx, request, responder| {
            let uri_str = request.uri().to_string();
            let auth_hdr = request
                .headers()
                .get("authorization")
                .and_then(|v| v.to_str().ok())
                .map(|s| s.to_string());
            tauri::async_runtime::spawn_blocking(move || {
                let target_url = uri_str
                    .split_once("url=")
                    .map(|(_, rest)| rest.split('&').next().unwrap_or(rest))
                    .map(percent_decode)
                    .unwrap_or_default();
                if !target_url.starts_with("http://")
                    || (parallel_preview() && !target_url.starts_with("http://127.0.0.4:8780/"))
                {
                    let resp = tauri::http::Response::builder()
                        .status(400)
                        .header("Content-Type", "text/plain")
                        .body(b"Invalid media proxy URL".to_vec())
                        .unwrap();
                    responder.respond(resp);
                    return;
                }
                let mut hdrs = HashMap::new();
                if let Some(a) = auth_hdr {
                    hdrs.insert("Authorization".to_string(), a);
                }
                match execute_http_binary(&target_url, "GET", &hdrs, None, 15000, 32 * 1024 * 1024) {
                    Ok(res) => {
                        let resp = tauri::http::Response::builder()
                            .status(res.status)
                            .header("Content-Type", res.content_type)
                            .header("Cache-Control", "private, max-age=3600")
                            .header("Access-Control-Allow-Origin", "http://tauri.localhost")
                            .body(res.body)
                            .unwrap();
                        responder.respond(resp);
                    }
                    Err(_) => {
                        let resp = tauri::http::Response::builder()
                            .status(502)
                            .header("Content-Type", "text/plain")
                            .body(Vec::new())
                            .unwrap();
                        responder.respond(resp);
                    }
                }
            });
        })
        .setup(|app| {
            let search_dirs = collect_mpv_search_dirs(app);
            app.manage(AppState {
                mpv: MpvController::new(search_dirs),
            });
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::Destroyed = event {
                if let Some(state) = window.try_state::<AppState>() {
                    state.mpv.stop();
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            avera_keyring_get,
            avera_keyring_set,
            avera_keyring_delete,
            avera_window_minimize,
            avera_window_toggle_maximize,
            avera_window_close,
            avera_window_start_dragging,
            avera_window_set_always_on_top,
            avera_boss_hide,
            avera_mpv_info,
            avera_mpv_load,
            avera_mpv_command,
            avera_mpv_state,
            avera_check_local_path,
            avera_open_external,
            avera_lan_discover,
            avera_http_request,
        ])
        .run(ctx)
        .expect("error while running AVera Desktop application");
}

#[cfg(test)]
mod security_tests {
    use super::{is_safe_external_target, pinned_keyring_service};

    #[test]
    fn keyring_service_is_pinned_to_avera_namespace() {
        assert_eq!(pinned_keyring_service("io.github.dogmicats.avera"), "io.github.dogmicats.avera");
        assert_eq!(
            pinned_keyring_service("io.github.dogmicats.avera.preview"),
            "io.github.dogmicats.avera.preview"
        );
        assert_eq!(pinned_keyring_service("WindowsLive"), "io.github.dogmicats.avera");
        assert_eq!(pinned_keyring_service("Chrome Safe Storage"), "io.github.dogmicats.avera");
    }

    #[test]
    fn external_target_blocks_shell_injection_and_executables() {
        assert!(is_safe_external_target("https://example.com/watch?id=1"));
        assert!(is_safe_external_target("http://192.168.1.2:8780/api/v1/media/play/1"));
        assert!(!is_safe_external_target("https://example.com/a|calc.exe"));
        assert!(!is_safe_external_target("https://example.com/a\" & calc.exe"));
        assert!(!is_safe_external_target("calc.exe"));
        assert!(!is_safe_external_target("javascript:alert(1)"));
        assert!(!is_safe_external_target("http://example.com/\r\nX-Inject: 1"));
    }
}

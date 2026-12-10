//! AVera Desktop (Tauri 2) Native Backend:
//! - OS Keyring (`avera_keyring_{get,set,delete}`) -> Windows Credential Manager / macOS Keychain
//! - Embedded Native `libmpv` Zero-Transcode Playback (`avera_mpv_*`)
//! - Frameless Window Controls, Always-On-Top Mini Window & Pure Mute+Minimize Boss Key
//! - LAN SMB Direct-Play Probe & External Player Escape Hatch

mod discovery;
mod mpv_engine;

use discovery::{discover_lan_servers, DiscoveredServer};
use mpv_engine::{MpvController, MpvLoadPayload, MpvLoadResult, NativeMpvInfo, NativeMpvState};
use std::path::{Path, PathBuf};
use std::process::Command;
use tauri::{Manager, State, Window};

struct AppState {
    mpv: MpvController,
}

/* =========================================================================
 * 1. OS Keyring (`avera_keyring_{get,set,delete}`)
 * ========================================================================= */

#[tauri::command]
fn avera_keyring_get(service: String, account: String) -> Option<String> {
    let entry = keyring::Entry::new(&service, &account).ok()?;
    entry.get_password().ok()
}

#[tauri::command]
fn avera_keyring_set(service: String, account: String, token: String) -> bool {
    match keyring::Entry::new(&service, &account) {
        Ok(entry) => entry.set_password(&token).is_ok(),
        Err(_) => false,
    }
}

#[tauri::command]
fn avera_keyring_delete(service: String, account: String) -> bool {
    match keyring::Entry::new(&service, &account) {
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

#[tauri::command]
fn avera_open_external(player: String, target: String) -> bool {
    let t = target.trim();
    if t.is_empty() {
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
        Command::new("cmd").args(["/C", "start", "", t]).spawn().is_ok()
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
    let subnet = force_subnet.unwrap_or(false);
    let budget = timeout_ms.unwrap_or(1100);
    tauri::async_runtime::spawn_blocking(move || discover_lan_servers(subnet, budget))
        .await
        .unwrap_or_default()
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

    tauri::Builder::default()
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
        ])
        .run(tauri::generate_context!())
        .expect("error while running AVera Desktop application");
}

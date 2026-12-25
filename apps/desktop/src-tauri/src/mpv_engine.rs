//! Native dynamic `libmpv` C-API v2 engine (LGPL dynamic library boundary).
//! Loads `libmpv-2.dll` (Windows) / `libmpv.2.dylib` (macOS) / `libmpv.so.2` (Linux)
//! at runtime without static GPL/LGPL linkage, configuring AVera's frozen playback parameters
//! (`hwdec=auto-safe`, `vo=gpu-next`, `keep-open=yes`, 256KB probe, 4MiB stream buffer, ASS native).

use libloading::{Library, Symbol};
use parking_lot::Mutex;
use serde::{Deserialize, Serialize};
use std::ffi::{CStr, CString};
use std::os::raw::{c_char, c_int, c_ulong, c_void};
use std::path::{Path, PathBuf};

type MpvHandle = *mut c_void;

type FnClientApiVersion = unsafe extern "C" fn() -> c_ulong;
type FnCreate = unsafe extern "C" fn() -> MpvHandle;
type FnInitialize = unsafe extern "C" fn(ctx: MpvHandle) -> c_int;
type FnSetOptionString =
    unsafe extern "C" fn(ctx: MpvHandle, name: *const c_char, data: *const c_char) -> c_int;
type FnSetPropertyString =
    unsafe extern "C" fn(ctx: MpvHandle, name: *const c_char, data: *const c_char) -> c_int;
type FnGetPropertyString =
    unsafe extern "C" fn(ctx: MpvHandle, name: *const c_char) -> *mut c_char;
type FnCommand = unsafe extern "C" fn(ctx: MpvHandle, args: *const *const c_char) -> c_int;
type FnTerminateDestroy = unsafe extern "C" fn(ctx: MpvHandle);
type FnFree = unsafe extern "C" fn(data: *mut c_void);

#[derive(Debug, Clone, Serialize)]
pub struct NativeMpvInfo {
    pub available: bool,
    pub version: String,
    pub vo: String,
    pub hwdec: String,
    pub lib_path: String,
    pub embedded_surface: bool,
}

#[derive(Debug, Clone, Serialize, Default)]
pub struct NativeMpvState {
    pub active: bool,
    pub playing: bool,
    pub paused: bool,
    pub position: f64,
    pub duration: f64,
    pub volume: f64,
    pub muted: bool,
    pub speed: f64,
    pub video_codec: String,
    pub audio_codec: String,
    pub width: i64,
    pub height: i64,
    pub hwdec_current: String,
    pub sub_delay: f64,
    pub media_title: String,
    pub eof: bool,
    pub error: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct MpvLoadPayload {
    pub url: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub start_sec: f64,
    #[serde(default)]
    pub subtitle_url: String,
    #[serde(default)]
    pub smb_path: String,
    #[serde(default)]
    pub auth_token: String,
    #[serde(default = "default_hwdec")]
    pub hwdec: String,
    #[serde(default = "default_vo")]
    pub vo: String,
}

fn default_hwdec() -> String {
    "auto-safe".to_string()
}

fn default_vo() -> String {
    "gpu-next".to_string()
}

#[derive(Debug, Clone, Serialize)]
pub struct MpvLoadResult {
    pub ok: bool,
    pub error: Option<String>,
    pub used_smb: bool,
}

struct MpvRuntime {
    lib: Library,
    lib_path: String,
    api_version: String,
    handle: Option<MpvHandle>,
    attached_sid: Option<String>,
    last_error: String,
    active_vo: String,
    active_hwdec: String,
}

// SAFETY: Access to `MpvRuntime` is serialized behind a `parking_lot::Mutex` and
// `libmpv` APIs are documented thread-safe when synchronized.
unsafe impl Send for MpvRuntime {}

pub struct MpvController {
    inner: Mutex<Option<MpvRuntime>>,
    search_dirs: Vec<PathBuf>,
}

impl MpvController {
    pub fn new(search_dirs: Vec<PathBuf>) -> Self {
        let ctrl = Self {
            inner: Mutex::new(None),
            search_dirs,
        };
        let _ = ctrl.ensure_loaded();
        ctrl
    }

    fn candidate_lib_names() -> &'static [&'static str] {
        #[cfg(target_os = "windows")]
        {
            &["libmpv-2.dll", "mpv-2.dll", "libmpv-1.dll", "mpv-1.dll"]
        }
        #[cfg(target_os = "macos")]
        {
            &["libmpv.2.dylib", "libmpv.dylib", "libmpv.1.dylib"]
        }
        #[cfg(all(not(target_os = "windows"), not(target_os = "macos")))]
        {
            &["libmpv.so.2", "libmpv.so", "libmpv.so.1"]
        }
    }

    fn try_load_library(&self) -> Result<(Library, String, String), String> {
        let mut candidates: Vec<PathBuf> = Vec::new();
        for dir in &self.search_dirs {
            for name in Self::candidate_lib_names() {
                let p = dir.join(name);
                if p.is_file() {
                    candidates.push(p);
                }
            }
        }
        for path in &candidates {
            if let Ok(lib) = unsafe { Library::new(path) } {
                let ver = Self::read_api_version(&lib);
                return Ok((lib, path.display().to_string(), ver));
            }
        }
        for name in Self::candidate_lib_names() {
            if let Ok(lib) = unsafe { Library::new(name) } {
                let ver = Self::read_api_version(&lib);
                return Ok((lib, (*name).to_string(), ver));
            }
        }
        Err("未找到 libmpv 动态库（请确认安装包内 resources/libmpv/libmpv-2.dll 或 libmpv.2.dylib 存在）".to_string())
    }

    fn read_api_version(lib: &Library) -> String {
        unsafe {
            if let Ok(sym) = lib.get::<Symbol<FnClientApiVersion>>(b"mpv_client_api_version\0") {
                let v = sym();
                let major = (v >> 16) & 0xFFFF;
                let minor = v & 0xFFFF;
                return format!("libmpv-api {major}.{minor}");
            }
        }
        "libmpv".to_string()
    }

    fn ensure_loaded(&self) -> Result<(), String> {
        let mut guard = self.inner.lock();
        if guard.is_some() {
            return Ok(());
        }
        let (lib, lib_path, api_version) = self.try_load_library()?;
        *guard = Some(MpvRuntime {
            lib,
            lib_path,
            api_version,
            handle: None,
            attached_sid: None,
            last_error: String::new(),
            active_vo: "gpu-next".to_string(),
            active_hwdec: "auto-safe".to_string(),
        });
        Ok(())
    }

    pub fn info(&self) -> NativeMpvInfo {
        let _ = self.ensure_loaded();
        let guard = self.inner.lock();
        if let Some(rt) = guard.as_ref() {
            NativeMpvInfo {
                available: true,
                version: rt.api_version.clone(),
                vo: rt.active_vo.clone(),
                hwdec: rt.active_hwdec.clone(),
                lib_path: rt.lib_path.clone(),
                embedded_surface: true,
            }
        } else {
            NativeMpvInfo {
                available: false,
                version: String::new(),
                vo: "gpu-next".to_string(),
                hwdec: "auto-safe".to_string(),
                lib_path: String::new(),
                embedded_surface: false,
            }
        }
    }

    fn destroy_handle(rt: &mut MpvRuntime) {
        rt.attached_sid = None;
        if let Some(h) = rt.handle.take() {
            unsafe {
                if let Ok(term) = rt.lib.get::<Symbol<FnTerminateDestroy>>(b"mpv_terminate_destroy\0") {
                    term(h);
                }
            }
        }
    }

    fn set_opt(lib: &Library, h: MpvHandle, key: &str, val: &str) {
        if let (Ok(ck), Ok(cv)) = (CString::new(key), CString::new(val)) {
            unsafe {
                if let Ok(f) = lib.get::<Symbol<FnSetOptionString>>(b"mpv_set_option_string\0") {
                    let _ = f(h, ck.as_ptr(), cv.as_ptr());
                }
            }
        }
    }

    fn set_prop(lib: &Library, h: MpvHandle, key: &str, val: &str) -> bool {
        if let (Ok(ck), Ok(cv)) = (CString::new(key), CString::new(val)) {
            unsafe {
                if let Ok(f) = lib.get::<Symbol<FnSetPropertyString>>(b"mpv_set_property_string\0") {
                    return f(h, ck.as_ptr(), cv.as_ptr()) >= 0;
                }
            }
        }
        false
    }

    fn get_prop(lib: &Library, h: MpvHandle, key: &str) -> Option<String> {
        let ck = CString::new(key).ok()?;
        unsafe {
            let f = lib.get::<Symbol<FnGetPropertyString>>(b"mpv_get_property_string\0").ok()?;
            let free_fn = lib.get::<Symbol<FnFree>>(b"mpv_free\0").ok()?;
            let ptr = f(h, ck.as_ptr());
            if ptr.is_null() {
                return None;
            }
            let s = CStr::from_ptr(ptr).to_string_lossy().into_owned();
            free_fn(ptr as *mut c_void);
            Some(s)
        }
    }

    fn run_cmd(lib: &Library, h: MpvHandle, args: &[&str]) -> bool {
        let cstrings: Vec<CString> = match args.iter().map(|s| CString::new(*s)).collect() {
            Ok(v) => v,
            Err(_) => return false,
        };
        let mut ptrs: Vec<*const c_char> = cstrings.iter().map(|s| s.as_ptr()).collect();
        ptrs.push(std::ptr::null());
        unsafe {
            if let Ok(f) = lib.get::<Symbol<FnCommand>>(b"mpv_command\0") {
                return f(h, ptrs.as_ptr()) >= 0;
            }
        }
        false
    }

    pub fn load(&self, payload: MpvLoadPayload) -> MpvLoadResult {
        if let Err(err) = self.ensure_loaded() {
            return MpvLoadResult {
                ok: false,
                error: Some(err),
                used_smb: false,
            };
        }
        let mut guard = self.inner.lock();
        let Some(rt) = guard.as_mut() else {
            return MpvLoadResult {
                ok: false,
                error: Some("libmpv 未就绪".to_string()),
                used_smb: false,
            };
        };

        Self::destroy_handle(rt);

        let handle = unsafe {
            match rt.lib.get::<Symbol<FnCreate>>(b"mpv_create\0") {
                Ok(create) => create(),
                Err(e) => {
                    return MpvLoadResult {
                        ok: false,
                        error: Some(format!("mpv_create 符号加载失败: {e}")),
                        used_smb: false,
                    }
                }
            }
        };
        if handle.is_null() {
            return MpvLoadResult {
                ok: false,
                error: Some("mpv_create 返回空指针".to_string()),
                used_smb: false,
            };
        }

        // AVera Frozen Desktop libmpv Parameters (tools/frozen_manifest.json + GOVERNANCE §5.3)
        let vo = if payload.vo.is_empty() { "gpu-next" } else { payload.vo.as_str() };
        let hwdec = if payload.hwdec.is_empty() { "auto-safe" } else { payload.hwdec.as_str() };
        Self::set_opt(&rt.lib, handle, "vo", vo);
        Self::set_opt(&rt.lib, handle, "hwdec", hwdec);
        Self::set_opt(&rt.lib, handle, "keep-open", "yes");
        Self::set_opt(&rt.lib, handle, "force-window", "yes");
        Self::set_opt(&rt.lib, handle, "osc", "yes");
        Self::set_opt(&rt.lib, handle, "osd-bar", "yes");
        Self::set_opt(&rt.lib, handle, "demuxer-readahead-secs", "20");
        Self::set_opt(&rt.lib, handle, "demuxer-max-bytes", "64MiB");
        Self::set_opt(&rt.lib, handle, "demuxer-max-back-bytes", "32MiB");
        Self::set_opt(&rt.lib, handle, "hr-seek", "no");
        Self::set_opt(&rt.lib, handle, "stream-buffer-size", "4MiB");
        Self::set_opt(&rt.lib, handle, "demuxer-lavf-probesize", "262144");
        Self::set_opt(&rt.lib, handle, "sub-auto", "fuzzy");
        Self::set_opt(&rt.lib, handle, "sub-ass", "yes");
        Self::set_opt(&rt.lib, handle, "sub-ass-override", "no");
        Self::set_opt(&rt.lib, handle, "title", if payload.title.is_empty() { "AVera · libmpv" } else { &payload.title });
        Self::set_opt(&rt.lib, handle, "force-media-title", &payload.title);

        if payload.start_sec > 1.0 {
            Self::set_opt(&rt.lib, handle, "start", &format!("{:.2}", payload.start_sec));
        }

        let used_smb = !payload.smb_path.trim().is_empty() && Path::new(payload.smb_path.trim()).exists();
        let target = if used_smb {
            payload.smb_path.trim().to_string()
        } else {
            if !payload.auth_token.trim().is_empty() {
                Self::set_opt(
                    &rt.lib,
                    handle,
                    "http-header-fields",
                    &format!("Authorization: Bearer {}", payload.auth_token.trim()),
                );
            }
            payload.url.trim().to_string()
        };

        let init_rc = unsafe {
            match rt.lib.get::<Symbol<FnInitialize>>(b"mpv_initialize\0") {
                Ok(init) => init(handle),
                Err(_) => -1,
            }
        };
        if init_rc < 0 {
            unsafe {
                if let Ok(term) = rt.lib.get::<Symbol<FnTerminateDestroy>>(b"mpv_terminate_destroy\0") {
                    term(handle);
                }
            }
            let msg = format!("mpv_initialize 失败 (code={init_rc})");
            rt.last_error = msg.clone();
            return MpvLoadResult {
                ok: false,
                error: Some(msg),
                used_smb,
            };
        }

        if !Self::run_cmd(&rt.lib, handle, &["loadfile", &target, "replace"]) {
            let msg = "mpv loadfile 执行失败".to_string();
            rt.last_error = msg.clone();
            Self::destroy_handle(rt);
            return MpvLoadResult {
                ok: false,
                error: Some(msg),
                used_smb,
            };
        }

        if !payload.subtitle_url.trim().is_empty() {
            let _ = Self::select_subtitle(rt, handle, Some(payload.subtitle_url.trim()));
        }

        rt.active_vo = vo.to_string();
        rt.active_hwdec = hwdec.to_string();
        rt.last_error.clear();
        rt.handle = Some(handle);

        MpvLoadResult {
            ok: true,
            error: None,
            used_smb,
        }
    }

    // Own only tracks added by this controller. Leave embedded and user-loaded tracks intact.
    fn select_subtitle(rt: &mut MpvRuntime, h: MpvHandle, url: Option<&str>) -> bool {
        if let Some(id) = rt.attached_sid.take() {
            Self::run_cmd(&rt.lib, h, &["sub-remove", &id]);
        }
        let Some(url) = url else {
            return Self::set_prop(&rt.lib, h, "sid", "no");
        };
        if !Self::run_cmd(&rt.lib, h, &["sub-add", url, "select"]) {
            Self::set_prop(&rt.lib, h, "sid", "no");
            return false;
        }
        rt.attached_sid = Self::get_prop(&rt.lib, h, "sid")
            .filter(|id| id.parse::<u32>().is_ok_and(|n| n > 0));
        rt.attached_sid.is_some()
    }

    pub fn command(&self, action: &str, value: Option<serde_json::Value>) -> bool {
        let mut guard = self.inner.lock();
        let Some(rt) = guard.as_mut() else {
            return false;
        };
        if action == "stop" {
            Self::destroy_handle(rt);
            return true;
        }
        let Some(h) = rt.handle else {
            return false;
        };

        match action {
            "pause" => Self::set_prop(&rt.lib, h, "pause", "yes"),
            "resume" => Self::set_prop(&rt.lib, h, "pause", "no"),
            "toggle" => Self::run_cmd(&rt.lib, h, &["cycle", "pause"]),
            "seek" => {
                let sec = value.and_then(|v| v.as_f64()).unwrap_or(0.0);
                Self::run_cmd(&rt.lib, h, &["seek", &format!("{sec:.2}"), "absolute"])
            }
            "seek_rel" => {
                let delta = value.and_then(|v| v.as_f64()).unwrap_or(0.0);
                Self::run_cmd(&rt.lib, h, &["seek", &format!("{delta:.2}"), "relative"])
            }
            "volume" => {
                let vol = value.and_then(|v| v.as_f64()).unwrap_or(90.0).clamp(0.0, 150.0);
                Self::set_prop(&rt.lib, h, "volume", &format!("{vol:.0}"))
            }
            "mute" => {
                let m = value.and_then(|v| v.as_bool()).unwrap_or(true);
                Self::set_prop(&rt.lib, h, "mute", if m { "yes" } else { "no" })
            }
            "speed" => {
                let sp = value.and_then(|v| v.as_f64()).unwrap_or(1.0).clamp(0.25, 4.0);
                Self::set_prop(&rt.lib, h, "speed", &format!("{sp:.2}"))
            }
            "sub_delay" => {
                let d = value.and_then(|v| v.as_f64()).unwrap_or(0.0);
                Self::set_prop(&rt.lib, h, "sub-delay", &format!("{d:.2}"))
            }
            "sub_scale" => {
                let sc = value.and_then(|v| v.as_f64()).unwrap_or(1.0).clamp(0.5, 3.0);
                Self::set_prop(&rt.lib, h, "sub-scale", &format!("{sc:.2}"))
            }
            "sub_off" => Self::select_subtitle(rt, h, None),
            "sub_add" => value.as_ref().and_then(|v| v.as_str())
                .filter(|url| !url.trim().is_empty())
                .is_some_and(|url| Self::select_subtitle(rt, h, Some(url))),
            "screenshot" => {
                if let Some(raw_name) = value.and_then(|v| v.as_str().map(|s| s.trim().to_string())) {
                    let safe_name = std::path::Path::new(&raw_name)
                        .file_name()
                        .and_then(|n| n.to_str())
                        .unwrap_or("")
                        .to_string();
                    let lower = safe_name.to_ascii_lowercase();
                    if safe_name.is_empty()
                        || safe_name.contains("..")
                        || !(lower.ends_with(".png") || lower.ends_with(".jpg") || lower.ends_with(".webp"))
                    {
                        return false;
                    }
                    let dir = std::env::temp_dir().join("avera-screenshots");
                    let _ = std::fs::create_dir_all(&dir);
                    let dst = dir.join(safe_name);
                    Self::run_cmd(&rt.lib, h, &["screenshot-to-file", &dst.to_string_lossy(), "subtitles"])
                } else {
                    Self::run_cmd(&rt.lib, h, &["screenshot", "subtitles"])
                }
            }
            _ => false,
        }
    }

    pub fn state(&self) -> NativeMpvState {
        let guard = self.inner.lock();
        let Some(rt) = guard.as_ref() else {
            return NativeMpvState::default();
        };
        let Some(h) = rt.handle else {
            return NativeMpvState {
                error: rt.last_error.clone(),
                ..Default::default()
            };
        };

        let paused = Self::get_prop(&rt.lib, h, "pause").as_deref() == Some("yes");
        let muted = Self::get_prop(&rt.lib, h, "mute").as_deref() == Some("yes");
        let eof = Self::get_prop(&rt.lib, h, "eof-reached").as_deref() == Some("yes");
        let position = Self::get_prop(&rt.lib, h, "time-pos")
            .and_then(|s| s.parse::<f64>().ok())
            .unwrap_or(0.0);
        let duration = Self::get_prop(&rt.lib, h, "duration")
            .and_then(|s| s.parse::<f64>().ok())
            .unwrap_or(0.0);
        let volume = Self::get_prop(&rt.lib, h, "volume")
            .and_then(|s| s.parse::<f64>().ok())
            .unwrap_or(100.0);
        let speed = Self::get_prop(&rt.lib, h, "speed")
            .and_then(|s| s.parse::<f64>().ok())
            .unwrap_or(1.0);
        let sub_delay = Self::get_prop(&rt.lib, h, "sub-delay")
            .and_then(|s| s.parse::<f64>().ok())
            .unwrap_or(0.0);
        let width = Self::get_prop(&rt.lib, h, "width")
            .and_then(|s| s.parse::<i64>().ok())
            .unwrap_or(0);
        let height = Self::get_prop(&rt.lib, h, "height")
            .and_then(|s| s.parse::<i64>().ok())
            .unwrap_or(0);

        NativeMpvState {
            active: true,
            playing: !paused && !eof,
            paused,
            position,
            duration,
            volume,
            muted,
            speed,
            video_codec: Self::get_prop(&rt.lib, h, "video-codec").unwrap_or_default(),
            audio_codec: Self::get_prop(&rt.lib, h, "audio-codec").unwrap_or_default(),
            width,
            height,
            hwdec_current: Self::get_prop(&rt.lib, h, "hwdec-current").unwrap_or_default(),
            sub_delay,
            media_title: Self::get_prop(&rt.lib, h, "media-title").unwrap_or_default(),
            eof,
            error: rt.last_error.clone(),
        }
    }

    pub fn stop(&self) {
        let mut guard = self.inner.lock();
        if let Some(rt) = guard.as_mut() {
            Self::destroy_handle(rt);
        }
    }
}

impl Drop for MpvController {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs, thread, time::{Duration, Instant}};

    #[test]
    #[ignore = "requires AVERA_TEST_LIBMPV_DIR pointing to an approved local libmpv"]
    fn selecting_and_disabling_external_subtitles_controls_the_live_track() {
        let lib = PathBuf::from(std::env::var_os("AVERA_TEST_LIBMPV_DIR").unwrap());
        assert!(lib.is_absolute() && MpvController::candidate_lib_names().iter().any(|n| lib.join(n).is_file()));
        let ctrl = MpvController::new(vec![lib.clone()]);
        assert!(Path::new(&ctrl.info().lib_path).starts_with(lib));
        let dir = std::env::temp_dir().join(format!("avera-track-{}", std::process::id()));
        fs::create_dir(&dir).unwrap();
        let video = dir.join("clip.y4m");
        let mut data = b"YUV4MPEG2 W16 H16 F4:1 Ip A1:1 C420jpeg\n".to_vec();
        for _ in 0..80 {
            data.extend_from_slice(b"FRAME\n");
            data.extend_from_slice(&[128; 384]);
        }
        fs::write(&video, data).unwrap();
        let sub = dir.join("manual.srt");
        let payload = serde_json::from_value(serde_json::json!({"url":video, "vo":"null"})).unwrap();
        assert!(ctrl.load(payload).ok);
        let deadline = Instant::now() + Duration::from_secs(6);
        while ctrl.state().width != 16 {
            assert!(Instant::now() < deadline, "fixture did not start");
            thread::sleep(Duration::from_millis(40));
        }
        assert!(ctrl.command("pause", None));
        let prop = |name| {
            let guard = ctrl.inner.lock();
            let rt = guard.as_ref().unwrap();
            MpvController::get_prop(&rt.lib, rt.handle.unwrap(), name).unwrap_or_default()
        };
        for line in ["first", "second", "first"] {
            fs::write(&sub, format!("1\n00:00:00,000 --> 00:00:19,000\n{line}\n")).unwrap();
            assert!(ctrl.command("sub_add", Some(serde_json::json!(sub))));
            assert_eq!(prop("track-list/count"), "2");
            assert_ne!(prop("sid"), "no");
            let deadline = Instant::now() + Duration::from_secs(2);
            while prop("sub-text").trim() != line {
                assert!(Instant::now() < deadline, "stale subtitle after switching");
                thread::sleep(Duration::from_millis(25));
            }
        }
        assert!(ctrl.command("sub_off", None));
        assert_eq!(prop("sid"), "no");
        assert_eq!(prop("track-list/count"), "1");
        assert!(ctrl.command("sub_off", None));
        ctrl.stop();
        assert!(!ctrl.state().active);
        fs::remove_file(sub).unwrap();
        fs::remove_file(video).unwrap();
        fs::remove_dir(dir).unwrap();
    }
}

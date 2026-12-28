//! 桌面版（macOS / Windows / Linux）壳实现：见原 main.rs 逻辑，入口由 lib.rs 的 run() 调用。
//! 拉风 · Tauri 2 壳
//! 职责与 Electron 版一致：托管 Python 后端（dlkit 守护进程）、IPC 代理 API、
//! 原生壳能力（托盘 / 关闭缩托盘 / 设置持久化与重启 / 文件定位 / 体检）。

use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU16, Ordering};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
#[cfg(target_os = "macos")]
use tauri::menu::Submenu;
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, RunEvent, State, WindowEvent};
use tauri_plugin_dialog::DialogExt;

const APP_VERSION: &str = env!("CARGO_PKG_VERSION");

static TRAY_STATUS: OnceLock<String> = OnceLock::new();

/* ------------------------------------------------------------------ backend state */

struct Backend {
    home: PathBuf,
    user_home: PathBuf,
    backend_dir: PathBuf,
    extension_dir: PathBuf,
    config_path: PathBuf,
    log_path: PathBuf,
    port: AtomicU16,
    child: Mutex<Option<Child>>,
}

fn resolve_resource(app: &AppHandle, name: &str) -> PathBuf {
    if let Ok(rd) = app.path().resource_dir() {
        let direct = rd.join(name);
        if direct.exists() {
            return direct;
        }
        let nested = rd.join("resources").join(name);
        if nested.exists() {
            return nested;
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            for cand in [dir.join(name), dir.join("Resources").join(name), dir.join("../Resources").join(name)] {
                if cand.exists() {
                    return cand;
                }
            }
        }
    }
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("resources").join(name)
}

impl Backend {
    fn new(app: &AppHandle) -> Self {
        let user_home = app.path().home_dir().unwrap_or_else(|_| PathBuf::from("."));
        let home = std::env::var_os("DLKIT_HOME")
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| user_home.join(".dlkit"));
        let backend_dir = resolve_resource(app, "backend");
        let extension_dir = resolve_resource(app, "extension");
        let config_path = home.join("config.json");
        let log_path = home.join("logs").join("shell-backend.log");
        Self {
            home,
            user_home,
            backend_dir,
            extension_dir,
            config_path,
            log_path,
            port: AtomicU16::new(18765),
            child: Mutex::new(None),
        }
    }

    fn default_config(&self) -> Value {
        json!({
            "save_dir": self.user_home.join("Downloads").join("dlkit").to_string_lossy(),
            "connections": 16,
            "min_split_size": "1M",
            "max_concurrent": 3,
            "web_host": "127.0.0.1",
            "web_port": 18765,
            "rpc_port": 16800,
            "video_format": "bv*+ba/b",
            "audio_only": false,
            "hf_mirror": false,
            "hf_transfer": false,
            "aria2c_bin": "",
            "ytdlp_bin": "",
            "ffmpeg_bin": "",
            "hf_bin": ""
        })
    }

    fn read_config(&self) -> Value {
        let mut base = self.default_config();
        if let Ok(text) = fs::read_to_string(&self.config_path) {
            if let Ok(Value::Object(map)) = serde_json::from_str::<Value>(&text) {
                if let Value::Object(ref mut dst) = base {
                    for (k, v) in map {
                        dst.insert(k, v);
                    }
                }
            }
        }
        base
    }

    fn write_config(&self, cfg: &Value) -> std::io::Result<()> {
        if let Some(parent) = self.config_path.parent() {
            fs::create_dir_all(parent)?;
        }
        let pretty = serde_json::to_string_pretty(cfg).unwrap_or_else(|_| "{}".into());
        fs::write(&self.config_path, format!("{pretty}\n"))
    }

    fn log_line(&self, msg: &str) {
        if let Some(parent) = self.log_path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(&self.log_path) {
            let _ = writeln!(f, "[lafeng-tauri] {msg}");
        }
    }

    fn read_tail(&self) -> String {
        let text = fs::read_to_string(&self.log_path).unwrap_or_default();
        let tail: String = text.chars().rev().take(1500).collect::<String>().chars().rev().collect();
        tail
    }

    fn start(&self) -> Result<bool, String> {
        let cfg = self.read_config();
        let port = cfg.get("web_port").and_then(|v| v.as_u64()).unwrap_or(18765) as u16;
        self.port.store(port, Ordering::SeqCst);
        if probe(port) {
            self.log_line(&format!("existing backend healthy on {port}; attach only"));
            return Ok(false);
        }
        let py = find_python();
        if let Some(parent) = self.log_path.parent() {
            fs::create_dir_all(parent).map_err(|e| e.to_string())?;
        }
        let out = OpenOptions::new().create(true).append(true).open(&self.log_path).map_err(|e| e.to_string())?;
        let err = out.try_clone().map_err(|e| e.to_string())?;
        self.log_line(&format!("spawn {} -m dlkit serve (cwd={})", py, self.backend_dir.display()));
        let mut cmd = Command::new(&py);
        cmd.args(["-m", "dlkit", "serve"])
            .current_dir(&self.backend_dir)
            .env("DLKIT_HOME", &self.home)
            .env("PYTHONUNBUFFERED", "1")
            .env("PYTHONPATH", &self.backend_dir)
            .stdin(Stdio::null())
            .stdout(Stdio::from(out))
            .stderr(Stdio::from(err));
        let child = cmd.spawn().map_err(|e| format!("无法启动 Python 后端（{py}）：{e}"))?;
        *self.child.lock().unwrap() = Some(child);
        for _ in 0..80 {
            std::thread::sleep(Duration::from_millis(250));
            let exited = {
                let mut guard = self.child.lock().unwrap();
                match guard.as_mut() {
                    Some(c) => match c.try_wait() {
                        Ok(Some(status)) => {
                            *guard = None;
                            Some(status.to_string())
                        }
                        _ => None,
                    },
                    None => Some("none".into()),
                }
            };
            if let Some(status) = exited {
                return Err(format!("后端进程提前退出（{status}）\n{}", self.read_tail()));
            }
            if probe(port) {
                return Ok(true);
            }
        }
        Err(format!("后端启动超时\n{}", self.read_tail()))
    }

    fn stop_owned(&self) {
        let child = self.child.lock().unwrap().take();
        let Some(mut child) = child else { return };
        let port = self.port.load(Ordering::SeqCst);
        let _ = http_call(port, "POST", "/api/shutdown", None, 1200);
        let deadline = Instant::now() + Duration::from_secs(5);
        loop {
            match child.try_wait() {
                Ok(Some(_)) => return,
                Ok(None) if Instant::now() < deadline => std::thread::sleep(Duration::from_millis(150)),
                _ => break,
            }
        }
        let _ = child.kill();
        let _ = child.wait();
    }

    fn stop_any(&self) {
        let owned = self.child.lock().unwrap().is_some();
        if owned {
            self.stop_owned();
            return;
        }
        let port = self.port.load(Ordering::SeqCst);
        if probe(port) {
            let _ = http_call(port, "POST", "/api/shutdown", None, 1200);
            for _ in 0..30 {
                std::thread::sleep(Duration::from_millis(200));
                if !probe(port) {
                    break;
                }
            }
        }
    }
}

/* ------------------------------------------------------------------ helpers */

fn find_python() -> String {
    if let Ok(p) = std::env::var("LAFENG_PYTHON") {
        if !p.is_empty() && Path::new(&p).exists() {
            return p;
        }
    }
    let mut dirs: Vec<PathBuf> = std::env::var_os("PATH")
        .map(|v| std::env::split_paths(&v).collect())
        .unwrap_or_default();
    for extra in ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"] {
        dirs.push(PathBuf::from(extra));
    }
    let names: &[&str] = if cfg!(windows) {
        &["python3.exe", "python3", "python.exe", "python"]
    } else {
        &["python3", "python"]
    };
    for dir in &dirs {
        for name in names {
            let p = dir.join(name);
            if p.is_file() {
                return p.to_string_lossy().into_owned();
            }
        }
    }
    if cfg!(windows) { "python".into() } else { "python3".into() }
}

fn parse_json_or(text: String) -> Value {
    serde_json::from_str(&text).unwrap_or(Value::String(text))
}

fn http_call(port: u16, method: &str, path: &str, body: Option<&Value>, timeout_ms: u64) -> Result<(u16, Value), String> {
    let agent = ureq::AgentBuilder::new().timeout(Duration::from_millis(timeout_ms)).build();
    let url = format!("http://127.0.0.1:{port}{path}");
    let resp = match method {
        "GET" => agent.get(&url).call(),
        "DELETE" => agent.delete(&url).call(),
        "POST" => {
            let payload = body.map(|v| v.to_string()).unwrap_or_else(|| "{}".into());
            agent.post(&url).set("Content-Type", "application/json").send_string(&payload)
        }
        _ => return Err(format!("不支持的方法 {method}")),
    };
    match resp {
        Ok(r) => {
            let st = r.status();
            let text = r.into_string().unwrap_or_default();
            Ok((st, parse_json_or(text)))
        }
        Err(ureq::Error::Status(code, r)) => {
            let text = r.into_string().unwrap_or_default();
            Ok((code, parse_json_or(text)))
        }
        Err(e) => Err(e.to_string()),
    }
}

fn probe(port: u16) -> bool {
    matches!(http_call(port, "GET", "/api/health", None, 600), Ok((200, _)))
}

fn merge_json(mut base: Value, patch: Value) -> Value {
    if let (Value::Object(ref mut dst), Value::Object(src)) = (&mut base, patch) {
        for (k, v) in src {
            dst.insert(k, v);
        }
    }
    base
}

fn open_url(target: &str) -> bool {
    #[cfg(target_os = "macos")]
    {
        Command::new("open").arg(target).status().map(|s| s.success()).unwrap_or(false)
    }
    #[cfg(target_os = "windows")]
    {
        Command::new("cmd").args(["/C", "start", "", target]).status().map(|s| s.success()).unwrap_or(false)
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        Command::new("xdg-open").arg(target).status().map(|s| s.success()).unwrap_or(false)
    }
}

fn reveal_in_manager(target: &str) -> bool {
    #[cfg(target_os = "macos")]
    {
        Command::new("open").args(["-R", target]).status().map(|s| s.success()).unwrap_or(false)
    }
    #[cfg(target_os = "windows")]
    {
        Command::new("explorer").arg(format!("/select,{target}")).status().map(|s| s.success()).unwrap_or(false)
    }
    #[cfg(all(unix, not(target_os = "macos")))]
    {
        let parent = Path::new(target).parent().map(|p| p.to_string_lossy().into_owned()).unwrap_or_else(|| target.into());
        open_url(&parent)
    }
}

fn show_main(app: &AppHandle) {
    if let Some(mini) = app.get_webview_window("mini") {
        let _ = mini.hide();
    }
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.show();
        let _ = win.unminimize();
        let _ = win.set_focus();
    }
}

fn ensure_mini_window(app: &AppHandle) -> tauri::Result<()> {
    if app.get_webview_window("mini").is_some() {
        return Ok(());
    }
    let win = tauri::WebviewWindowBuilder::new(app, "mini", tauri::WebviewUrl::App("mini.html".into()))
        .title("拉风迷你")
        .inner_size(300.0, 64.0)
        .decorations(false)
        .transparent(true)
        .always_on_top(true)
        .skip_taskbar(true)
        .resizable(false)
        .shadow(false)
        .visible(false)
        .focused(false)
        .accept_first_mouse(true)
        .build()?;
    let _ = win.hide();
    Ok(())
}

fn position_mini(app: &AppHandle, mini: &tauri::WebviewWindow) {
    if let Ok(Some(monitor)) = app.primary_monitor() {
        let ms = monitor.scale_factor();
        let pos = monitor.position();
        let size = monitor.size();
        let sw = size.width as f64 / ms;
        let sx = pos.x as f64 / ms;
        let sy = pos.y as f64 / ms;
        // 300 宽 + 右边距 14 + 让开顶部菜单栏 40
        let x = sx + sw - 300.0 - 14.0;
        let y = sy + 40.0;
        let _ = mini.set_position(tauri::LogicalPosition::new(x, y));
    }
}

fn enter_mini_impl(app: &AppHandle) -> bool {
    let Some(mini) = app.get_webview_window("mini") else { return false };
    position_mini(app, &mini);
    if let Some(main) = app.get_webview_window("main") {
        let _ = main.hide();
    }
    let _ = mini.show();
    let _ = mini.set_focus();
    true
}

#[tauri::command]
fn enter_mini(app: AppHandle) -> bool {
    enter_mini_impl(&app)
}

#[tauri::command]
fn exit_mini(app: AppHandle) -> bool {
    if let Some(mini) = app.get_webview_window("mini") {
        let _ = mini.hide();
    }
    show_main(&app);
    true
}

/* ------------------------------------------------------------------ commands */

#[tauri::command]
fn app_info(_app: AppHandle, state: State<'_, Backend>) -> Value {
    let cfg = state.read_config();
    json!({
        "version": APP_VERSION,
        "platform": std::env::consts::OS,
        "port": state.port.load(Ordering::SeqCst),
        "config": cfg,
        "extDir": state.extension_dir.to_string_lossy(),
        "saveDir": cfg.get("save_dir").cloned().unwrap_or(Value::Null),
        "isPackaged": cfg!(not(debug_assertions)),
        "dlkitHome": state.home.to_string_lossy(),
        "backendLog": state.log_path.to_string_lossy(),
        "shell": "tauri"
    })
}

#[tauri::command]
async fn api_request(app: AppHandle, method: String, path: String, body: Option<Value>) -> Value {
    if !path.starts_with('/') {
        return json!({"status": 0, "data": {"error": "非法接口路径"}});
    }
    let m = method.to_uppercase();
    if !["GET", "POST", "DELETE"].contains(&m.as_str()) {
        return json!({"status": 0, "data": {"error": "非法方法"}});
    }
    let state = app.state::<Backend>();
    let port = state.port.load(Ordering::SeqCst);
    match http_call(port, &m, &path, body.as_ref(), 5000) {
        Ok((status, data)) => json!({"status": status, "data": data}),
        Err(e) => json!({"status": 0, "data": {"error": format!("后端未连接（{e}）")}}),
    }
}

#[tauri::command]
async fn config_save(app: AppHandle, patch: Value) -> Value {
    let state = app.state::<Backend>();
    let merged = merge_json(state.read_config(), patch);
    if let Err(e) = state.write_config(&merged) {
        return json!({"ok": false, "error": format!("写入配置失败：{e}"), "port": state.port.load(Ordering::SeqCst)});
    }
    state.stop_any();
    match state.start() {
        Ok(_) => json!({"ok": true, "port": state.port.load(Ordering::SeqCst), "config": state.read_config()}),
        Err(e) => json!({"ok": false, "error": e, "port": state.port.load(Ordering::SeqCst), "config": state.read_config()}),
    }
}

#[tauri::command]
async fn choose_dir(app: AppHandle) -> Option<String> {
    let start_dir = {
        let state = app.state::<Backend>();
        state.read_config().get("save_dir").and_then(|v| v.as_str()).map(PathBuf::from)
    };
    let (tx, rx) = std::sync::mpsc::channel::<Option<String>>();
    let mut builder = app.dialog().file().set_title("选择保存目录");
    if let Some(d) = start_dir {
        if d.exists() {
            builder = builder.set_directory(d);
        }
    }
    builder.pick_folder(move |folder| {
        let _ = tx.send(folder.map(|f| f.to_string()));
    });
    tauri::async_runtime::spawn_blocking(move || rx.recv().ok().flatten())
        .await
        .ok()
        .flatten()
}

#[tauri::command]
fn open_path(state: State<'_, Backend>, target: String) -> bool {
    let cfg = state.read_config();
    let save = cfg.get("save_dir").and_then(|v| v.as_str()).unwrap_or("").to_string();
    if !target.is_empty() {
        let p = Path::new(&target);
        if p.is_dir() {
            return open_url(&target);
        }
        if p.is_file() {
            return reveal_in_manager(&target);
        }
    }
    if save.is_empty() {
        return false;
    }
    let _ = fs::create_dir_all(&save);
    open_url(&save)
}

#[tauri::command]
fn reveal_path(target: String) -> bool {
    if target.is_empty() {
        return false;
    }
    let p = Path::new(&target);
    if p.is_dir() {
        open_url(&target)
    } else if p.is_file() {
        reveal_in_manager(&target)
    } else {
        false
    }
}

#[tauri::command]
fn extension_reveal(state: State<'_, Backend>) -> bool {
    if state.extension_dir.exists() {
        open_url(&state.extension_dir.to_string_lossy())
    } else {
        false
    }
}

#[tauri::command]
fn open_external(url: String) -> bool {
    if url.starts_with("http://") || url.starts_with("https://") {
        open_url(&url)
    } else {
        false
    }
}

#[tauri::command]
async fn engine_doctor(app: AppHandle) -> String {
    let state = app.state::<Backend>();
    let py = find_python();
    let out = Command::new(&py)
        .args(["-m", "dlkit", "doctor"])
        .current_dir(&state.backend_dir)
        .env("DLKIT_HOME", &state.home)
        .env("PYTHONPATH", &state.backend_dir)
        .output();
    match out {
        Ok(o) => format!("{}{}", String::from_utf8_lossy(&o.stdout), String::from_utf8_lossy(&o.stderr)),
        Err(e) => format!("体检失败：{e}"),
    }
}

#[tauri::command]
fn tray_status(app: AppHandle, text: String) {
    if let Some(tray) = app.tray_by_id("main") {
        let _ = tray.set_tooltip(Some(format!("拉风 · {text}")));
    }
}

#[tauri::command]
fn app_quit(app: AppHandle) {
    app.exit(0);
}

#[tauri::command]
fn dev_report(payload: String) {
    let _ = TRAY_STATUS.set(payload.clone());
    println!("[dev] tasks {payload}");
    let _ = std::io::stdout().flush();
}

/* ------------------------------------------------------------------ tray & hooks */

#[cfg(target_os = "macos")]
fn setup_app_menu(app: &AppHandle) -> tauri::Result<()> {
    use tauri::menu::AboutMetadata;
    let app_menu = Submenu::with_items(
        app,
        "拉风",
        true,
        &[
            &PredefinedMenuItem::about(app, Some("关于拉风"), Some(AboutMetadata::default()))?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::hide(app, Some("隐藏拉风"))?,
            &PredefinedMenuItem::hide_others(app, Some("隐藏其他"))?,
            &PredefinedMenuItem::show_all(app, Some("显示全部"))?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::quit(app, Some("退出拉风"))?,
        ],
    )?;
    let edit_menu = Submenu::with_items(
        app,
        "编辑",
        true,
        &[
            &PredefinedMenuItem::undo(app, Some("撤销"))?,
            &PredefinedMenuItem::redo(app, Some("重做"))?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::cut(app, Some("剪切"))?,
            &PredefinedMenuItem::copy(app, Some("复制"))?,
            &PredefinedMenuItem::paste(app, Some("粘贴"))?,
            &PredefinedMenuItem::select_all(app, Some("全选"))?,
        ],
    )?;
    let window_menu = Submenu::with_items(
        app,
        "窗口",
        true,
        &[
            &PredefinedMenuItem::minimize(app, Some("最小化"))?,
            &PredefinedMenuItem::maximize(app, Some("缩放"))?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::close_window(app, Some("关闭窗口"))?,
        ],
    )?;
    let menu = Menu::with_items(app, &[&app_menu, &edit_menu, &window_menu])?;
    app.set_menu(menu)?;
    Ok(())
}

fn setup_tray(app: &AppHandle) -> tauri::Result<()> {
    let show = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
    let mini = MenuItem::with_id(app, "mini", "迷你悬浮窗（右上角）", true, None::<&str>)?;
    let open_dir = MenuItem::with_id(app, "open-dir", "打开保存目录", true, None::<&str>)?;
    let sep = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, "quit", "退出拉风", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show, &mini, &open_dir, &sep, &quit])?;
    let icon = tauri::image::Image::from_bytes(include_bytes!("../assets/trayTemplate@2x.png"))?;
    TrayIconBuilder::with_id("main")
        .icon_templated(icon)
        .tooltip("拉风 · 下载台")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_main(tray.app_handle());
            }
        })
        .on_menu_event(|app, event| match event.id().as_ref() {
            "show" => show_main(app),
            "mini" => {
                enter_mini_impl(app);
            }
            "open-dir" => {
                let state = app.state::<Backend>();
                let cfg = state.read_config();
                if let Some(dir) = cfg.get("save_dir").and_then(|v| v.as_str()) {
                    let _ = fs::create_dir_all(dir);
                    let _ = open_url(dir);
                }
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .build(app)?;
    Ok(())
}

fn schedule_dev_hooks(app: &AppHandle) {
    let url = match std::env::var("LAFENG_TEST_URL") {
        Ok(u) if !u.is_empty() => u,
        _ => return,
    };
    let delay = std::env::var("LAFENG_TEST_DELAY")
        .ok()
        .and_then(|v| v.parse::<u64>().ok())
        .unwrap_or(2800);
    let wait = std::env::var("LAFENG_TEST_WAIT")
        .ok()
        .and_then(|v| v.parse::<u64>().ok())
        .unwrap_or(9000);
    let handle = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(delay));
        if let Some(win) = handle.get_webview_window("main") {
            let js = format!(
                "(() => {{ const i = document.getElementById('urlInput'); i.value = {}; document.getElementById('addForm').dispatchEvent(new Event('submit', {{ cancelable: true, bubbles: true }})); return true; }})()",
                serde_json::to_string(&url).unwrap_or_default()
            );
            let _ = win.eval(&js);
        }
        std::thread::sleep(Duration::from_millis(wait));
        if let Some(win) = handle.get_webview_window("main") {
            let report = "(() => { const p = JSON.stringify((window.__qn && window.__qn.tasks || []).map(t => ({ id: t.id, title: t.title, kind: t.kind, status: t.status, progress: t.progress, error: t.error, file_path: t.file_path }))); window.__TAURI__.core.invoke('dev_report', { payload: p }); return true; })()";
            let _ = win.eval(report);
        }
        std::thread::sleep(Duration::from_millis(1000));
        {
            let state = handle.state::<Backend>();
            state.stop_owned();
        }
        handle.exit(0);
    });
}


fn schedule_config_test(app: &AppHandle) {
    let patch = match std::env::var("LAFENG_TEST_SAVE_JSON") {
        Ok(v) if !v.is_empty() => v,
        _ => return,
    };
    let delay = std::env::var("LAFENG_TEST_SAVE_DELAY")
        .ok()
        .and_then(|v| v.parse::<u64>().ok())
        .unwrap_or(3200);
    let handle = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(delay));
        if let Some(win) = handle.get_webview_window("main") {
            let js = format!(
                "window.__TAURI__.core.invoke('config_save', {{ patch: {patch} }}).then(r => window.__TAURI__.core.invoke('dev_report', {{ payload: 'CONFIG ' + JSON.stringify(r) }})).catch(e => window.__TAURI__.core.invoke('dev_report', {{ payload: 'CONFIGERR ' + String(e) }})); true"
            );
            let _ = win.eval(&js);
        }
        std::thread::sleep(Duration::from_millis(6500));
        {
            let state = handle.state::<Backend>();
            state.stop_owned();
        }
        handle.exit(0);
    });
}

fn schedule_mini_test(app: &AppHandle) {
    let delay = match std::env::var("LAFENG_TEST_MINI") {
        Ok(v) => v.parse::<u64>().unwrap_or(0),
        Err(_) => 0,
    };
    if delay == 0 {
        return;
    }
    let handle = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(delay));
        let ok = enter_mini_impl(&handle);
        println!("[dev] enter_mini -> {ok}");
        let _ = std::io::stdout().flush();
    });
}

fn schedule_eval_test(app: &AppHandle) {
    let js = match std::env::var("LAFENG_TEST_EVAL") {
        Ok(v) if !v.is_empty() => v,
        _ => return,
    };
    let delay = std::env::var("LAFENG_TEST_EVAL_DELAY")
        .ok()
        .and_then(|v| v.parse::<u64>().ok())
        .unwrap_or(3200);
    let handle = app.clone();
    std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(delay));
        if let Some(win) = handle.get_webview_window("main") {
            let _ = win.eval(&js);
        }
        std::thread::sleep(Duration::from_millis(2600));
        {
            let state = handle.state::<Backend>();
            state.stop_owned();
        }
        handle.exit(0);
    });
}

/* ------------------------------------------------------------------ main */


pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            show_main(app);
        }))
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            app_info,
            api_request,
            config_save,
            choose_dir,
            open_path,
            reveal_path,
            extension_reveal,
            open_external,
            engine_doctor,
            tray_status,
            app_quit,
            enter_mini,
            exit_mini,
            dev_report
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            let backend = Backend::new(&handle);
            if let Err(e) = backend.start() {
                println!("[backend] start failed: {e}");
            }
            app.manage(backend);

            if let Some(win) = app.get_webview_window("main") {
                let w = win.clone();
                let h_close = handle.clone();
                win.on_window_event(move |event| {
                    if let WindowEvent::CloseRequested { api, .. } = event {
                        api.prevent_close();
                        if !enter_mini_impl(&h_close) {
                            let _ = w.hide();
                        }
                    }
                });
            }
            #[cfg(target_os = "macos")]
            let _ = setup_app_menu(&handle);
            let _ = ensure_mini_window(&handle);
            let _ = setup_tray(&handle);
            schedule_dev_hooks(&handle);
            schedule_config_test(&handle);
            schedule_mini_test(&handle);
            schedule_eval_test(&handle);
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application");

    app.run(|app_handle, event| match event {
        RunEvent::ExitRequested { .. } | RunEvent::Exit => {
            let state = app_handle.state::<Backend>();
            state.stop_owned();
        }
        #[cfg(target_os = "macos")]
        RunEvent::Reopen { .. } => {
            show_main(app_handle);
        }
        _ => {}
    });
}

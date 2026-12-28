//! 安卓精简版移动端实现：Tauri mobile + Rust 原生直链下载引擎。
//!
//! 与桌面版共用 `renderer/` + `bridge.js`（window.lafeng 接口一致）：
//! - `api_request` 在本地实现与 dlkit 相同的任务 API（GET /api/tasks、POST /api/tasks、/api/tasks/<id>/<action>）
//! - 直链：Range 分段并行（最多 4 段）、断点续传、暂停/继续/取消/重试/删除、实时进度与速度
//! - 视频站 / m3u8 / HuggingFace 仓库链接不做（返回明确错误，引导用桌面版）
//! - 文件落在应用专属目录（app_data_dir/Download），无需存储权限

use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use futures_util::StreamExt;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use tauri::{AppHandle, Manager, State};
use tokio::io::{AsyncSeekExt, AsyncWriteExt};

const APP_VERSION: &str = env!("CARGO_PKG_VERSION");
const MAX_CONCURRENT: usize = 2;
const SEGMENTS: u64 = 4;
const MIN_SPLIT: u64 = 2 * 1024 * 1024;

/* ------------------------------------------------------------------ data */

#[derive(Clone, Serialize, Deserialize, Default)]
struct Segment {
    start: u64,
    end: u64,
    #[serde(default)]
    done: u64,
}

#[derive(Clone, Serialize, Deserialize)]
struct Task {
    id: u64,
    url: String,
    kind: String,
    title: String,
    status: String,
    progress: f64,
    downloaded: u64,
    total: u64,
    speed: u64,
    eta: u64,
    file_path: String,
    error: String,
    created_at: f64,
    updated_at: f64,
    #[serde(default)]
    filename: Option<String>,
    #[serde(default)]
    ranges: bool,
    #[serde(default)]
    segments: Vec<Segment>,
}

struct Inner {
    dir: PathBuf,
    meta_path: PathBuf,
    tasks: Vec<Task>,
    next_id: u64,
    handles: HashMap<u64, tauri::async_runtime::JoinHandle<()>>,
    last_bytes: HashMap<u64, u64>,
    dirty: bool,
}

pub struct MobileState {
    inner: Arc<Mutex<Inner>>,
    dir: PathBuf,
}

fn now_ts() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

impl Inner {
    fn load(dir: PathBuf) -> Self {
        let meta_path = dir.parent().unwrap_or(Path::new(".")).join("tasks.json");
        let mut tasks: Vec<Task> = fs::read_to_string(&meta_path)
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default();
        // 上次被系统杀掉的 running → 重新排队自动续传
        for t in tasks.iter_mut() {
            if t.status == "running" {
                t.status = "queued".to_string();
                t.speed = 0;
                t.eta = 0;
                t.updated_at = now_ts();
            }
        }
        let next_id = tasks.iter().map(|t| t.id).max().unwrap_or(0) + 1;
        Self {
            dir,
            meta_path,
            tasks,
            next_id,
            handles: HashMap::new(),
            last_bytes: HashMap::new(),
            dirty: false,
        }
    }

    fn save(&mut self) {
        if let Some(parent) = self.meta_path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        if let Ok(text) = serde_json::to_string_pretty(&self.tasks) {
            let tmp = self.meta_path.with_extension("json.tmp");
            if fs::write(&tmp, text).is_ok() {
                let _ = fs::rename(&tmp, &self.meta_path);
            }
        }
        self.dirty = false;
    }

    fn abort(&mut self, id: u64) {
        if let Some(handle) = self.handles.remove(&id) {
            handle.abort();
        }
        self.last_bytes.remove(&id);
    }
}

/* ------------------------------------------------------------------ url helpers */

fn percent_decode(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut out: Vec<u8> = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            let hi = (bytes[i + 1] as char).to_digit(16);
            let lo = (bytes[i + 2] as char).to_digit(16);
            if let (Some(h), Some(l)) = (hi, lo) {
                out.push((h * 16 + l) as u8);
                i += 3;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn filename_from_url(url: &str) -> String {
    let no_frag = url.split('#').next().unwrap_or(url);
    let no_query = no_frag.split('?').next().unwrap_or(no_frag);
    let raw = no_query.trim_end_matches('/').rsplit('/').next().unwrap_or("");
    let decoded = percent_decode(raw);
    let cleaned: String = decoded
        .chars()
        .map(|c| {
            if c.is_control() || matches!(c, '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|') {
                '_'
            } else {
                c
            }
        })
        .collect();
    let name = cleaned.trim().trim_matches('.').to_string();
    if name.is_empty() {
        "download.bin".to_string()
    } else {
        name.chars().take(120).collect()
    }
}

fn parse_content_disposition(v: &str) -> Option<String> {
    for part in v.split(';') {
        let p = part.trim();
        if let Some(rest) = p.strip_prefix("filename*=") {
            let val = rest.trim_matches('"');
            if let Some((_, enc)) = val.split_once("''") {
                return Some(percent_decode(enc));
            }
            return Some(percent_decode(val));
        }
    }
    for part in v.split(';') {
        let p = part.trim();
        if let Some(rest) = p.strip_prefix("filename=") {
            let val = rest.trim_matches('"').trim();
            if !val.is_empty() {
                return Some(val.to_string());
            }
        }
    }
    None
}

fn unsupported_reason(url: &str) -> Option<String> {
    let lower = url.to_lowercase();
    if !(lower.starts_with("http://") || lower.starts_with("https://")) {
        return Some("安卓精简版只支持 http(s) 直链".into());
    }
    let host = url
        .parse::<reqwest::Url>()
        .ok()
        .and_then(|u| u.host_str().map(|h| h.to_lowercase()))
        .unwrap_or_default();
    const VIDEO_HOSTS: &[&str] = &[
        "youtube.com", "youtu.be", "bilibili.com", "b23.tv", "twitter.com", "x.com", "tiktok.com",
        "douyin.com", "vimeo.com", "twitch.tv", "reddit.com", "instagram.com", "weibo.com",
        "xiaohongshu.com", "nicovideo.jp", "dailymotion.com", "facebook.com",
    ];
    for h in VIDEO_HOSTS {
        if host == *h || host.ends_with(&format!(".{h}")) {
            return Some(format!("安卓精简版暂不支持视频站（{h}），请把链接交给桌面版拉风"));
        }
    }
    let path = lower.split('?').next().unwrap_or("").to_string();
    if path.ends_with(".m3u8") || path.ends_with(".mpd") {
        return Some("安卓精简版暂不支持 m3u8 / mpd 流，请用桌面版".into());
    }
    if host == "huggingface.co" || host == "hf.co" || host.ends_with(".hf-mirror.com") || host == "hf-mirror.com" {
        return Some("安卓精简版暂不支持 HuggingFace 仓库链接，请改用 /resolve/ 单文件直链，或在桌面版下载".into());
    }
    None
}

/* ------------------------------------------------------------------ engine */

fn report_progress(inner: &Arc<Mutex<Inner>>, id: u64, idx: usize, delta: u64) {
    let mut g = inner.lock().unwrap();
    if let Some(t) = g.tasks.iter_mut().find(|t| t.id == id) {
        if t.status != "running" {
            return;
        }
        t.downloaded = t.downloaded.saturating_add(delta);
        if let Some(seg) = t.segments.get_mut(idx) {
            seg.done = seg.done.saturating_add(delta);
        }
        if t.total > 0 {
            t.progress = (t.downloaded as f64 / t.total as f64).clamp(0.0, 1.0);
        }
        t.updated_at = now_ts();
    }
    g.dirty = true;
}

fn set_failed(inner: &Arc<Mutex<Inner>>, id: u64, err: &str) {
    let mut g = inner.lock().unwrap();
    g.abort(id);
    if let Some(t) = g.tasks.iter_mut().find(|t| t.id == id) {
        if t.status == "canceled" || t.status == "paused" {
            return;
        }
        t.status = "failed".into();
        t.error = err.chars().take(280).collect();
        t.speed = 0;
        t.eta = 0;
        t.updated_at = now_ts();
    }
    g.dirty = true;
}

fn finish_done(inner: &Arc<Mutex<Inner>>, id: u64) {
    let mut g = inner.lock().unwrap();
    g.abort(id);
    if let Some(t) = g.tasks.iter_mut().find(|t| t.id == id) {
        if t.status != "running" {
            return;
        }
        if t.total == 0 {
            t.total = t.downloaded;
        }
        t.status = "done".into();
        t.progress = 1.0;
        t.downloaded = t.total;
        t.speed = 0;
        t.eta = 0;
        t.error.clear();
        t.updated_at = now_ts();
        for seg in t.segments.iter_mut() {
            if t.ranges && t.total > 0 {
                seg.done = seg.end.saturating_sub(seg.start) + 1;
            }
        }
    }
    g.dirty = true;
}

struct Probe {
    total: u64,
    ranges: bool,
    filename: String,
}

async fn probe(client: &reqwest::Client, url: &str) -> Result<Probe, String> {
    // 用 Range: bytes=0-0 探测：能拿到 206 + Content-Range 最可靠；200 也能从 Content-Length 得知大小
    let resp = client
        .get(url)
        .header("Range", "bytes=0-0")
        .send()
        .await
        .map_err(|e| format!("无法连接：{e}"))?;
    let status = resp.status();
    let headers = resp.headers().clone();
    let mut total = 0u64;
    let ranges: bool;
    if status.as_u16() == 206 {
        ranges = true;
        if let Some(cr) = headers.get("content-range").and_then(|v| v.to_str().ok()) {
            if let Some((_, t)) = cr.rsplit_once('/') {
                total = t.trim().parse().unwrap_or(0);
            }
        }
        let _ = resp.bytes().await;
    } else if status.is_success() {
        total = headers
            .get("content-length")
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.parse::<u64>().ok())
            .unwrap_or(0);
        ranges = headers
            .get("accept-ranges")
            .and_then(|v| v.to_str().ok())
            .map(|v| v.to_ascii_lowercase().contains("bytes"))
            .unwrap_or(false);
        drop(resp);
    } else {
        return Err(format!("HTTP {}", status.as_u16()));
    }
    let filename = headers
        .get("content-disposition")
        .and_then(|v| v.to_str().ok())
        .and_then(parse_content_disposition)
        .map(|n| {
            let cleaned: String = n
                .chars()
                .map(|c| if c.is_control() || matches!(c, '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|') { '_' } else { c })
                .collect();
            cleaned.trim().to_string()
        })
        .filter(|n| !n.is_empty())
        .unwrap_or_else(|| filename_from_url(url));
    Ok(Probe { total, ranges, filename })
}

async fn download_segment(
    inner: Arc<Mutex<Inner>>,
    id: u64,
    idx: usize,
    client: reqwest::Client,
    url: String,
    path: PathBuf,
    seg: Segment,
    ranges: bool,
    total: u64,
) -> Result<(), String> {
    let known = total > 0 && ranges;
    let mut done: u64 = if known { seg.done } else { 0 };
    let seg_len: u64 = if known { seg.end.saturating_sub(seg.start) + 1 } else { 0 };
    if known && done >= seg_len {
        return Ok(());
    }
    let mut file = tokio::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .open(&path)
        .await
        .map_err(|e| format!("打开文件失败：{e}"))?;
    if known {
        file.seek(std::io::SeekFrom::Start(seg.start + done))
            .await
            .map_err(|e| e.to_string())?;
    } else {
        // 未知总长：从头写（单流）
        let _ = file.set_len(0).await;
        file.seek(std::io::SeekFrom::Start(0)).await.map_err(|e| e.to_string())?;
    }

    let mut attempts: u32 = 0;
    loop {
        let mut req = client.get(&url);
        if known {
            req = req.header("Range", format!("bytes={}-{}", seg.start + done, seg.end));
        }
        let resp = match req.send().await {
            Ok(r) => r,
            Err(e) => {
                attempts += 1;
                if attempts > 5 {
                    return Err(format!("连接失败：{e}"));
                }
                tokio::time::sleep(Duration::from_millis(700 * attempts as u64)).await;
                continue;
            }
        };
        let st = resp.status();
        if known && st.as_u16() != 206 {
            return Err(format!("服务器未按分段返回（HTTP {}），无法多线程/续传", st.as_u16()));
        }
        if !st.is_success() && st.as_u16() != 206 {
            attempts += 1;
            if attempts > 5 {
                return Err(format!("HTTP {}", st.as_u16()));
            }
            tokio::time::sleep(Duration::from_millis(700 * attempts as u64)).await;
            continue;
        }
        let mut stream = resp.bytes_stream();
        let mut pending: u64 = 0;
        let mut last_sync = Instant::now();
        let mut stream_ok = true;
        loop {
            match stream.next().await {
                Some(Ok(chunk)) => {
                    if chunk.is_empty() {
                        continue;
                    }
                    if let Err(e) = file.write_all(&chunk).await {
                        return Err(format!("写入失败：{e}"));
                    }
                    let n = chunk.len() as u64;
                    done += n;
                    pending += n;
                    if pending >= 256 * 1024 || last_sync.elapsed() >= Duration::from_millis(300) {
                        report_progress(&inner, id, idx, pending);
                        pending = 0;
                        last_sync = Instant::now();
                    }
                }
                Some(Err(_)) => {
                    stream_ok = false;
                    break;
                }
                None => break,
            }
        }
        if pending > 0 {
            report_progress(&inner, id, idx, pending);
        }
        let _ = file.flush().await;
        if stream_ok {
            if known {
                if done >= seg_len {
                    return Ok(());
                }
                attempts += 1;
                if attempts > 5 {
                    return Err("下载不完整（服务器提前断开）".into());
                }
                tokio::time::sleep(Duration::from_millis(600)).await;
                file.seek(std::io::SeekFrom::Start(seg.start + done))
                    .await
                    .map_err(|e| e.to_string())?;
                continue;
            }
            return Ok(());
        }
        // 流中断 → 重试
        attempts += 1;
        if attempts > 5 {
            return Err("网络中断，重试次数过多".into());
        }
        tokio::time::sleep(Duration::from_millis(700 * attempts as u64)).await;
        if known {
            file.seek(std::io::SeekFrom::Start(seg.start + done))
                .await
                .map_err(|e| e.to_string())?;
        } else {
            done = 0;
            let _ = file.set_len(0).await;
            file.seek(std::io::SeekFrom::Start(0)).await.map_err(|e| e.to_string())?;
        }
    }
}

async fn run_task(inner: Arc<Mutex<Inner>>, id: u64) {
    // 读取任务当前快照
    let snapshot = {
        let g = inner.lock().unwrap();
        match g.tasks.iter().find(|t| t.id == id) {
            Some(t) if t.status == "running" => Some((t.url.clone(), t.total, t.segments.clone(), t.filename.clone(), t.file_path.clone(), t.ranges)),
            _ => None,
        }
    };
    let Some((url, mut total, mut segments, filename_opt, file_path_opt, mut ranges)) = snapshot else { return };
    let client = match reqwest::Client::builder()
        .user_agent("lafeng-android/0.2")
        .connect_timeout(Duration::from_secs(15))
        .build()
    {
        Ok(c) => c,
        Err(e) => {
            set_failed(&inner, id, &format!("网络客户端初始化失败：{e}"));
            return;
        }
    };
    let dir = { inner.lock().unwrap().dir.clone() };
    let mut file_path: PathBuf = if !file_path_opt.is_empty() {
        PathBuf::from(&file_path_opt)
    } else {
        dir.join(filename_opt.clone().unwrap_or_else(|| filename_from_url(&url)))
    };

    if total == 0 || segments.is_empty() {
        let pr = match probe(&client, &url).await {
            Ok(p) => p,
            Err(e) => {
                set_failed(&inner, id, &format!("探测失败：{e}"));
                return;
            }
        };
        total = pr.total;
        ranges = pr.ranges;
        let fname = pr.filename;
        file_path = dir.join(&fname);
        let new_segments: Vec<Segment> = if pr.ranges && total >= MIN_SPLIT {
            let n = SEGMENTS.min(total);
            let chunk = (total + n - 1) / n;
            (0..n)
                .filter_map(|i| {
                    let s = i * chunk;
                    if s >= total {
                        None
                    } else {
                        let e = ((i + 1) * chunk).min(total) - 1;
                        Some(Segment { start: s, end: e, done: 0 })
                    }
                })
                .collect()
        } else if pr.ranges && total > 0 {
            vec![Segment { start: 0, end: total - 1, done: 0 }]
        } else {
            vec![Segment { start: 0, end: 0, done: 0 }]
        };
        let _ = tokio::fs::create_dir_all(&dir).await;
        match tokio::fs::File::create(&file_path).await {
            Ok(f) => {
                if total > 0 {
                    let _ = f.set_len(total).await;
                }
            }
            Err(e) => {
                set_failed(&inner, id, &format!("创建文件失败：{e}"));
                return;
            }
        }
        {
            let mut g = inner.lock().unwrap();
            if let Some(t) = g.tasks.iter_mut().find(|t| t.id == id) {
                if t.status != "running" {
                    return;
                }
                t.total = total;
                t.ranges = pr.ranges;
                t.filename = Some(fname);
                t.file_path = file_path.to_string_lossy().to_string();
                t.segments = new_segments.clone();
                t.updated_at = now_ts();
            }
            g.dirty = true;
        }
        segments = new_segments;
    }

    if let Some(parent) = file_path.parent() {
        let _ = tokio::fs::create_dir_all(parent).await;
    }

    let mut set = tokio::task::JoinSet::new();
    for (idx, seg) in segments.iter().enumerate() {
        let seg = seg.clone();
        let inner2 = inner.clone();
        let client2 = client.clone();
        let url2 = url.clone();
        let path2 = file_path.clone();
        set.spawn(async move { download_segment(inner2, id, idx, client2, url2, path2, seg, ranges, total).await });
    }
    let mut first_err: Option<String> = None;
    while let Some(res) = set.join_next().await {
        match res {
            Ok(Ok(())) => {}
            Ok(Err(e)) => {
                if first_err.is_none() {
                    first_err = Some(e);
                }
                set.abort_all();
            }
            Err(e) => {
                if first_err.is_none() && !e.is_cancelled() {
                    first_err = Some(format!("任务被中断：{e}"));
                }
                set.abort_all();
            }
        }
    }
    if let Some(e) = first_err {
        set_failed(&inner, id, &e);
        return;
    }
    finish_done(&inner, id);
}

fn dispatch_pending(inner: &Arc<Mutex<Inner>>) {
    let mut g = inner.lock().unwrap();
    let mut running = g.tasks.iter().filter(|t| t.status == "running").count();
    let mut queued: Vec<u64> = g.tasks.iter().filter(|t| t.status == "queued").map(|t| t.id).collect();
    queued.sort();
    let mut start = Vec::new();
    for id in queued {
        if running >= MAX_CONCURRENT {
            break;
        }
        if let Some(t) = g.tasks.iter_mut().find(|t| t.id == id) {
            if t.status == "queued" {
                t.status = "running".into();
                t.error.clear();
                t.speed = 0;
                t.eta = 0;
                t.updated_at = now_ts();
                start.push(id);
                running += 1;
            }
        }
    }
    if start.is_empty() {
        return;
    }
    g.dirty = true;
    for id in start {
        let handle = tauri::async_runtime::spawn(run_task(inner.clone(), id));
        g.handles.insert(id, handle);
    }
}

async fn ticker(inner: Arc<Mutex<Inner>>) {
    loop {
        tokio::time::sleep(Duration::from_millis(900)).await;
        dispatch_pending(&inner);
        let mut g = inner.lock().unwrap();
        let prev = g.last_bytes.clone();
        let mut next: HashMap<u64, u64> = HashMap::new();
        for t in g.tasks.iter_mut() {
            if t.status == "running" {
                let old = prev.get(&t.id).copied().unwrap_or(t.downloaded);
                let delta = t.downloaded.saturating_sub(old);
                t.speed = delta;
                if t.total > 0 && t.downloaded > 0 {
                    let prog = (t.downloaded as f64 / t.total as f64).clamp(0.0, 1.0);
                    if (prog - t.progress).abs() > 1e-4 {
                        t.progress = prog;
                    }
                    t.eta = if delta > 0 && t.total > t.downloaded {
                        (t.total - t.downloaded) / delta
                    } else {
                        0
                    };
                } else {
                    t.eta = 0;
                }
                next.insert(t.id, t.downloaded);
            }
        }
        g.last_bytes = next;
        if g.dirty {
            g.save();
        }
    }
}

/* ------------------------------------------------------------------ commands */

#[tauri::command]
fn app_info(state: State<'_, MobileState>) -> Value {
    let dir = state.dir.to_string_lossy().to_string();
    json!({
        "version": APP_VERSION,
        "platform": "android",
        "port": 0,
        "config": { "save_dir": dir, "connections": SEGMENTS, "max_concurrent": MAX_CONCURRENT, "hf_mirror": false },
        "extDir": "",
        "saveDir": dir,
        "isPackaged": true,
        "shell": "tauri"
    })
}

fn add_task(g: &mut Inner, url: String) -> u64 {
    let id = g.next_id;
    g.next_id += 1;
    let title = filename_from_url(&url);
    let t = Task {
        id,
        url,
        kind: "direct".into(),
        title,
        status: "queued".into(),
        progress: 0.0,
        downloaded: 0,
        total: 0,
        speed: 0,
        eta: 0,
        file_path: String::new(),
        error: String::new(),
        created_at: now_ts(),
        updated_at: now_ts(),
        filename: None,
        ranges: false,
        segments: Vec::new(),
    };
    g.tasks.insert(0, t);
    g.dirty = true;
    id
}

fn api_response(inner: &Arc<Mutex<Inner>>, method: &str, path: &str, body: Option<&Value>) -> (u16, Value) {
    let method = method.to_uppercase();
    if path == "/api/tasks" && method == "GET" {
        let g = inner.lock().unwrap();
        let tasks = g.tasks.clone();
        let dir = g.dir.to_string_lossy().to_string();
        return (
            200,
            json!({ "tasks": tasks, "config": { "save_dir": dir, "max_concurrent": MAX_CONCURRENT, "connections": SEGMENTS } }),
        );
    }
    if path == "/api/tasks" && method == "POST" {
        let text = body
            .and_then(|b| b.get("text"))
            .and_then(|v| v.as_str())
            .unwrap_or("");
        let urls: Vec<String> = text.lines().map(|l| l.trim().to_string()).filter(|l| !l.is_empty()).collect();
        if urls.is_empty() {
            return (400, json!({"error": "没有可提交的链接"}));
        }
        for u in &urls {
            if let Some(reason) = unsupported_reason(u) {
                return (400, json!({"error": reason}));
            }
        }
        let mut ids = Vec::new();
        {
            let mut g = inner.lock().unwrap();
            for u in urls {
                ids.push(add_task(&mut g, u));
            }
        }
        dispatch_pending(inner);
        {
            let mut g = inner.lock().unwrap();
            g.save();
        }
        return (201, json!({"ids": ids}));
    }
    if let Some(rest) = path.strip_prefix("/api/tasks/") {
        let mut parts = rest.split('/');
        let id: Result<u64, _> = parts.next().unwrap_or("").parse();
        let action = parts.next().unwrap_or("");
        let Ok(id) = id else {
            return (404, json!({"error": "任务不存在"}));
        };
        let mut g = inner.lock().unwrap();
        let Some(pos) = g.tasks.iter().position(|t| t.id == id) else {
            return (409, json!({"error": "任务不存在"}));
        };
        let status = g.tasks[pos].status.clone();
        match action {
            "cancel" => {
                if status == "done" || status == "failed" || status == "canceled" {
                    return (409, json!({"error": "任务已经结束，无需取消"}));
                }
                g.abort(id);
                if let Some(t) = g.tasks.iter_mut().find(|t| t.id == id) {
                    t.status = "canceled".into();
                    t.speed = 0;
                    t.eta = 0;
                    t.updated_at = now_ts();
                }
                g.dirty = true;
                g.save();
                drop(g);
                dispatch_pending(inner);
                return (200, json!({"ok": true}));
            }
            "pause" => {
                if status != "running" {
                    return (409, json!({"error": "只有下载中的任务才能暂停"}));
                }
                g.abort(id);
                if let Some(t) = g.tasks.iter_mut().find(|t| t.id == id) {
                    t.status = "paused".into();
                    t.speed = 0;
                    t.eta = 0;
                    t.updated_at = now_ts();
                }
                g.dirty = true;
                g.save();
                return (200, json!({"ok": true}));
            }
            "resume" => {
                if status != "paused" {
                    return (409, json!({"error": "任务当前不在暂停状态"}));
                }
                if let Some(t) = g.tasks.iter_mut().find(|t| t.id == id) {
                    t.status = "running".into();
                    t.error.clear();
                    t.speed = 0;
                    t.eta = 0;
                    t.updated_at = now_ts();
                }
                g.dirty = true;
                let handle = tauri::async_runtime::spawn(run_task(inner.clone(), id));
                g.handles.insert(id, handle);
                g.save();
                return (200, json!({"ok": true}));
            }
            "retry" => {
                if status != "failed" && status != "canceled" && status != "done" {
                    return (409, json!({"error": "只有已结束的任务能重试"}));
                }
                g.abort(id);
                if let Some(t) = g.tasks.iter_mut().find(|t| t.id == id) {
                    t.status = "queued".into();
                    t.progress = 0.0;
                    t.downloaded = 0;
                    t.total = 0;
                    t.speed = 0;
                    t.eta = 0;
                    t.error.clear();
                    t.file_path.clear();
                    t.segments.clear();
                    t.ranges = false;
                    t.updated_at = now_ts();
                }
                g.dirty = true;
                g.save();
                drop(g);
                dispatch_pending(inner);
                return (200, json!({"ok": true}));
            }
            "delete" => {
                if status != "failed" && status != "canceled" && status != "done" {
                    return (409, json!({"error": "只能删除已结束的任务，进行中的请先取消"}));
                }
                g.abort(id);
                g.tasks.remove(pos);
                g.dirty = true;
                g.save();
                return (200, json!({"ok": true}));
            }
            _ => return (404, json!({"error": "未知操作"})),
        }
    }
    (404, json!({"error": "not found"}))
}

#[tauri::command]
async fn api_request(app: AppHandle, method: String, path: String, body: Option<Value>) -> Value {
    let state = app.state::<MobileState>();
    let inner = state.inner.clone();
    let (status, data) = api_response(&inner, &method, &path, body.as_ref());
    json!({ "status": status, "data": data })
}

#[tauri::command]
fn config_save(_patch: Option<Value>) -> Value {
    json!({"ok": false, "error": "安卓精简版暂不支持修改设置"})
}

#[tauri::command]
fn open_path(_target: Option<String>) -> bool {
    false
}

/* ------------------------------------------------------------------ entry */

pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![app_info, api_request, config_save, open_path])
        .setup(|app| {
            // 安卓：download_dir() = getExternalFilesDir(DIRECTORY_DOWNLOADS)
            // → /storage/emulated/0/Android/data/com.lafeng.downloader/files/Download
            // 无需存储权限，USB/文件管理器可直接取到
            let dir = app.path().download_dir().unwrap_or_else(|_| {
                app.path().app_data_dir().unwrap_or_else(|_| PathBuf::from(".")).join("Download")
            });
            let _ = fs::create_dir_all(&dir);
            let inner = Arc::new(Mutex::new(Inner::load(dir.clone())));
            app.manage(MobileState { inner: inner.clone(), dir });
            // 待处理任务立即派发（不用等第一个 tick）
            let inner2 = inner.clone();
            tauri::async_runtime::spawn(async move {
                dispatch_pending(&inner2);
                ticker(inner2).await;
            });
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running lafeng");
}

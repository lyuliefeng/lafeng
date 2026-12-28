//! 拉风 · 跨平台入口：桌面走 desktop 模块（Tauri 桌面 + Python dlkit 后端），
//! 安卓走 mobile 模块（Tauri mobile + Rust 原生直链下载引擎）。

#[cfg(desktop)]
mod desktop;
#[cfg(mobile)]
mod mobile;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    #[cfg(desktop)]
    desktop::run();
    #[cfg(mobile)]
    mobile::run();
}

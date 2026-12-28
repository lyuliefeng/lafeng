# 拉风 · 本地高速下载台

> 把「多线程下载器」那层收费壳拆掉，用开源件拼回一条自己的流水线：**aria2c**（分段加速/续传）· **yt-dlp**（1800+ 站点视频 + m3u8/mpd）· **ffmpeg**（合轨）· **hf download**（HuggingFace 大模型）。
> 无激活码、无广告、无会员；macOS / Windows / Android 三端。

![主界面](lafeng-tauri/docs/screenshot-main.png)

## 下载安装（v0.2.0）

| 平台 | 直接下载 | 说明 |
|---|---|---|
| macOS (Apple Silicon) | [lafeng-0.2.0-arm64.dmg](https://github.com/lyuliefeng/lafeng/releases/download/v0.2.0/lafeng-0.2.0-arm64.dmg) | 1.9 MB；首次打开需右键 → 打开（ad-hoc 签名、未公证）；运行需 Python 3.9+ 与 aria2c / yt-dlp / ffmpeg / hf |
| Windows (x64) | [lafeng-0.2.0-x64-setup.exe](https://github.com/lyuliefeng/lafeng/releases/download/v0.2.0/lafeng-0.2.0-x64-setup.exe) | 1.4 MB NSIS 安装包；cargo-xwin 交叉编译、**未在 Windows 实机验证**；未签名（SmartScreen 选「仍要运行」）；需 Python 3.10+ 与引擎在 PATH，见 `lafeng-tauri/docs/WINDOWS.md` |
| Android (arm64-v8a · 7.0+) | [lafeng-0.2.0-android-arm64.apk](https://github.com/lyuliefeng/lafeng/releases/download/v0.2.0/lafeng-0.2.0-android-arm64.apk) | 7.3 MB 已签名；**精简直链版**（4 段并发 / 断点续传 / 暂停继续 / 速度 ETA）；视频站与 HF 仓库请用桌面版，详见 `lafeng-tauri/docs/ANDROID.md` |

SHA-256 校验和与版本说明见 [Releases · v0.2.0](https://github.com/lyuliefeng/lafeng/releases/tag/v0.2.0)。

## 这个仓库里有什么

| 目录 | 说明 |
|---|---|
| `lafeng-tauri/` | **拉风 Tauri 2 版（主力）**：Rust 壳 + 系统 WebView，桌面三端（macOS / Windows / Linux）与 **Android 精简原生直链版**；含浏览器嗅探扩展、本地面板、迷你悬浮窗。dmg 仅 ~1.9 MB。README 见 `lafeng-tauri/README.md` |
| `lafeng/` | 拉风 Electron 版（同界面/同后端）：`npm start`，适合对照与兜底；README 见 `lafeng/README.md` |
| `dlkit/` | 下载引擎与 CLI：Python 标准库实现的守护进程 + SQLite 队列 + 本地 Web 面板；`dl get/add/list/serve`。README 见 `dlkit/README.md` |

三端共用同一份前端界面（`lafeng/renderer`，由 `lafeng-tauri/scripts/sync.sh` 同步到 Tauri 工程）与同一套接口约定（`window.lafeng`）。

## 平台支持状态

| 平台 | 状态 | 产物 | 文档 |
|---|---|---|---|
| macOS (arm64) | ✅ 已构建并真机验证 | `lafeng-0.2.0-arm64.dmg`（~1.9 MB） | `lafeng-tauri/README.md` |
| Windows (x64) | 🟢 已用 cargo-xwin 交叉编译出 NSIS 安装包（未在 Windows 实机运行） | `拉风_0.2.0_x64-setup.exe`（~1.4 MB） | `lafeng-tauri/docs/WINDOWS.md` |
| Android (arm64-v8a) | 🟢 精简直链版，Android 16 模拟器实测（下载/续传/暂停/速度/持久化/sha 校验） | `lafeng-0.2.0-android-arm64.apk`（~7.3 MB，已签名） | `lafeng-tauri/docs/ANDROID.md` |

> 构建产物（dmg/exe/apk）、`node_modules`、Rust `target/`、签名 keystore 不入库（见 `.gitignore`）；按各子项目 README 可重新构建。

## 核心能力

- **自动分流**：视频页/m3u8 → yt-dlp(+ffmpeg)；直链 → aria2c 16 连接分段续传；`hf://` 与 HF 链接 → `hf download`（支持 `hf-mirror.com` 与实时百分比/速度/ETA）
- **队列与面板**：任务队列、并发控制、暂停/继续（直链）、取消/重试/删除、实时进度/速度/ETA、产物定位
- **壳能力（Tauri）**：托盘常驻、关闭缩右上角迷你悬浮窗（点一下回主窗）、设置是否重启引擎、引擎体检、单实例、浏览器嗅探扩展（页面悬浮按钮 + m3u8/mp4 流嗅探）
- **Android 精简版**：Rust 原生直链引擎（4 段 Range 并发/断点续传/暂停继续/速度 ETA/任务持久化），文件存应用外部目录；视频站/HF 仓库请在桌面版下载

## 快速开始（开发）

```sh
# 引擎与 CLI
cd dlkit && ./bin/dl doctor && ./bin/dl add <链接>

# 桌面 GUI（Tauri，推荐）
cd lafeng-tauri && npm install
sh scripts/sync.sh            # 同步 renderer / dlkit / extension
./node_modules/.bin/tauri dev # 或 tauri build

# Electron 版
cd lafeng && npm install && npm start

# Android（环境要求与签名说明见 lafeng-tauri/docs/ANDROID.md）
cd lafeng-tauri && ./node_modules/.bin/tauri android build --apk --target aarch64
```

运行环境：macOS 需要 Python 3.9+、aria2c/yt-dlp/ffmpeg、`hf`（详见 `lafeng-tauri/README.md`）；Windows 见 `docs/WINDOWS.md`。

## 致谢与许可

底层全部站在开源项目肩膀上：aria2 / yt-dlp / FFmpeg / huggingface_hub / Tauri / Electron。
本项目代码以 MIT 许可发布（见 `LICENSE`）。

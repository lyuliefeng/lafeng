# 拉风 · 安卓精简版（A 方案：精简原生直链版）— 2026-12-28 已实现并真机（模拟器）验证

> 产物：`dist/lafeng-0.2.0-android-arm64.apk`（7.3 MB，arm64-v8a，`com.lafeng.downloader`，versionName 0.2.0）
> SHA-256：`314f1698d91d1c07642eca4552209cdc801daf64e2b87bb9518a4e5b948b7bad`

<p align="center">
  <img src="docs/screenshot-android-running.png" width="250" alt="安卓运行中">
  <img src="docs/screenshot-android-paused.png" width="250" alt="安卓已暂停">
  <img src="docs/screenshot-android-done.png" width="250" alt="安卓已完成">
</p>

## 能做什么 / 不能做什么

| 项 | 状态 |
|---|---|
| HTTP(S) 直链多线程分段下载（≤4 段 Range 并行） | ✅ |
| 断点续传（暂停/继续；被杀进程重启后自动续传；服务器不支持 Range 时退化为单流） | ✅ |
| 实时进度 % / 已下载 / 总大小 / 速度 / ETA（速度 1 秒粒度） | ✅ |
| 暂停 / 继续 / 取消 / 重试 / 删除、最多 2 个并发、任务持久化（`tasks.json`） | ✅ |
| 跟桌面一致的界面（同一份 `renderer/`，`body.mobile` 精简布局） | ✅ |
| 视频站（YouTube/B站等）、m3u8/mpd、HuggingFace 仓库链接 | ❌ 提交时返回 400 中文提示，引导用桌面版（HF 可用 `/resolve/` 单文件直链） |
| 后台常驻/通知栏前台服务、MediaStore 公共下载目录、打开/分享已下载文件 | ❌ MVP 未做（应用切后台可能被系统暂停；文件在应用专属外部目录，见下） |

## 实现架构（与桌面共用一套骨架）

- **平台分流**：`src/lib.rs` `run()` → 桌面 `mod desktop`（原 Tauri 桌面壳 + Python dlkit）、安卓 `mod mobile`（`src/mobile.rs`，纯 Rust 下载引擎）。`src/main.rs` 仅 `lafeng_lib::run()`；`Cargo.toml` 增加 `[lib] name="lafeng_lib" crate-type=["staticlib","cdylib","rlib"]`，桌面插件（single-instance/dialog/ureq）用 `[target.'cfg(not(android/ios))'.dependencies]` 隔离，安卓依赖 `tokio + reqwest(rustls) + futures-util`。
- **bridge 不变**：`renderer/bridge.js` 仍把 `window.__TAURI__` 包成 `window.lafeng`；安卓 `api_request` 在 Rust 内实现与 dlkit 相同的接口（`GET/POST /api/tasks`、`POST /api/tasks/<id>/<pause|resume|cancel|retry|delete>`、`app_info`），前端 `app.js` 零改动即可跑，只看 `info.platform === "android"` 加 `body.mobile` 并去掉「打开」按钮。
- **下载引擎**（`mobile.rs`）：
  - 探测：`GET` + `Range: bytes=0-0` 取 `Content-Range` 总长 / `Accept-Ranges` / `Content-Disposition` 文件名；
  - `total ≥ 2MB` 且支持 Range → 切 4 段，各自 `Range: bytes=a-b` 流式写入同一预分配文件（独立文件句柄 + seek 偏移并发写）；单流兜底支持未知总长；
  - 每 256KB 或 300ms 汇报一次字节增量；1 秒 ticker 计算速度/ETA/进度并落盘 `tasks.json`；每段最多重试 5 次（断点续传从 `seg.done` 继续）；
  - 暂停/取消：`JoinHandle::abort()` 掉整个任务（JoinSet drop 会中止子段），状态与 `seg.done` 已持久化，继续时从断点续写；
  - 任务数据：`Vec<Task>` + `serde_json`，进程被杀后重启把 `running` 改回 `queued` 自动续传。
- **存储目录**：`app.path().download_dir()` → `/storage/emulated/0/Android/data/com.lafeng.downloader/files/Download/`（`getExternalFilesDir(DIRECTORY_DOWNLOADS)`，免存储权限，USB/文件管理器/adb 可见）；任务状态在同级 `files/tasks.json`。
- **安卓工程**（`src-tauri/gen/android`，`tauri android init` 生成后做了 4 处修改）：
  1. `gradle-wrapper.properties` 换腾讯云 Gradle 9.9.2 镜像（services.gradle.org 本机不通）
  2. `build.gradle.kts` / `buildSrc/build.gradle.kts` 仓库前插阿里云 google/public 镜像（保留 google()/mavenCentral() 兜底）
  3. `app/build.gradle.kts` release 也设 `manifestPlaceholders["usesCleartextTraffic"]="true"`（允许 http 直链；debug 默认已是 true）
  4. `tauri.conf.json` 的 `mini` 窗口加 `"create": false`（**安卓不支持多窗口**，启动创建第二个窗口会 panic `failed to create window`）；桌面在 `desktop.rs::ensure_mini_window()` 里手动用 `WebviewWindowBuilder` 创建同配置迷你窗，行为不变。
- **签名**：本地 `android-signing/lafeng-release.jks`（alias `lafeng`，store/key 口令本地保存、**不入库**，RSA2048/10000 天自签）；构建后 `zipalign -f -p 4` + `apksigner sign`。换签名会导致覆盖安装失败，请保留此 keystore。

## 本机工具链（从零装好，位于用户目录，不在仓库内）

- JDK 21：conda-forge `openjdk=21.0.13.1` → 复制到 `~/.local/share/lafeng-tools/jdk21`（`java -version` 21.0.13 ✓）
- Android SDK：`~/Library/Android/sdk`（cmdline-tools 13114758、platform-tools、`platforms;android-37.0`、`build-tools;37.0.0`、`ndk;29.0.13846066`、`emulator` 37.3.10、`system-images;android-36;google_apis;arm64-v8a`，共约 9.1 GB）
- Rust：`rustup target add aarch64-linux-android armv7-linux-androideabi x86_64-linux-android`（另 `tauri android init` 自动补了 `i686-linux-android`）
- 模拟器 AVD：`lafeng`（Pixel 6，Android 16 / API 36，Google APIs arm64，Hypervisor.Framework 加速）
- Gradle：首次构建自动从腾讯镜像下载 9.9.2 到 `~/.gradle`；依赖走阿里云/Google/MavenCentral

### 构建命令

```sh
export JAVA_HOME="$HOME/.local/share/lafeng-tools/jdk21"
export ANDROID_HOME="$HOME/Library/Android/sdk"
export NDK_HOME="$ANDROID_HOME/ndk/29.0.13846066"
export PATH="$JAVA_HOME/bin:$ANDROID_HOME/platform-tools:$ANDROID_HOME/build-tools/37.0.0:$HOME/.cargo/bin:$ANDROID_HOME/cmdline-tools/latest/bin:$PATH"

cd lafeng-tauri
CI=true ./node_modules/.bin/tauri android build --debug --apk --target aarch64   # 调试包（可用 WebView CDP）
CI=true ./node_modules/.bin/tauri android build --apk --target aarch64            # 发布包（未签名）

SRC=src-tauri/gen/android/app/build/outputs/apk/universal/release/app-universal-release-unsigned.apk
zipalign -f -p 4 "$SRC" /tmp/lafeng-aligned.apk
apksigner sign --ks android-signing/lafeng-release.jks --ks-pass pass:<你的签名口令> \
  --key-pass pass:<你的签名口令> --ks-key-alias lafeng \
  --out dist/lafeng-0.2.0-android-arm64.apk /tmp/lafeng-aligned.apk
apksigner verify --print-certs dist/lafeng-0.2.0-android-arm64.apk
```

模拟器：`emulator -avd lafeng -no-window -no-audio -no-boot-anim -gpu swiftshader_indirect -no-snapshot`；
安装：`adb install -r dist/lafeng-0.2.0-android-arm64.apk`；`adb shell am start -n com.lafeng.downloader/.MainActivity`。

## 验证记录（Android 16 / API 36 模拟器，2026-12-28）

**debug 包**（`adb forward tcp:9222 localabstract:webview_devtools_remote_<pid>` + CDP `Runtime.evaluate` 驱动）

- 首启崩溃排查：`Failed to setup app: runtime error: failed to create window` → 原因是配置里的第二个窗口（mini）在 Android 上创建失败；`mini create:false` + 桌面动态建窗后正常，`body.mobile=true`、`window.__lafeng` 桥接正常
- **多线程分段**：提交 `test.bin`（3,145,728 B，fixture 支持 Range）→ 4 个段各 `done=786432`；设备文件 `sha256=1c3c65f4…46ae` 与预期一致
- **实时进度/速度/ETA**：`slow.bin`（涓流）运行中读到 `progress 0.202 · downloaded 636,992 · speed 372,512 B/s · eta 6s`，四段并行推进；界面截图见 `screenshot-android-running.png`（`20% · 622 KB / 3.0 MB · ⚡ 364 KB/s · 剩 0:06`）
- **暂停冻结/继续续传**：`pause` → `paused · speed 0 · downloaded 595,040`，1.5 秒后仍 `595,040`；`resume` 1.4 秒后 `running · progress 0.297 · downloaded 935,680`（从断点续，不是重下）→ 最终 done，4 段各 786432，`sha256` 一致
- **错误处理**：`https://www.youtube.com/watch?v=abc` → `{"status":400,"error":"安卓精简版暂不支持视频站（youtube.com），请把链接交给桌面版拉风"}`
- **取消/重试/删除**：cancel→canceled；retry→running；cancel→delete→GET 列表不含该任务
- **持久化**：`am force-stop` 后重开，3 条 done 任务从 `tasks.json` 原样恢复

**release 签名包**（未上调试桥，用 `adb shell input tap/text/keyevent` 模拟真实触摸输入）

- 卸载 debug → 安装签名 APK → 点输入框输入 `http://10.0.2.2:18991/test.bin` + 回车 → 界面显示 `test.bin 已完成 100% 3.0 MB`（`screenshot-android-rel`/done 截图）
- 最终存储路径核验：`/storage/emulated/0/Android/data/com.lafeng.downloader/files/Download/test.bin`，大小 3,145,728，`sha256=1c3c65f4…46ae` 与预期一致（外部文件目录，免 root / 免存储权限）
- `apksigner verify`：v3 签名，证书 `CN=Lafeng, OU=Personal, O=Lafeng`；`aapt2 badging`：`package com.lafeng.downloader · versionName 0.2.0 · targetSdk 37 · native-code arm64-v8a · label 拉风`

## 已知边界 / 后续

- **仅直链**：视频站/m3u8/HF 仓库不支持（返回中文错误）；这三类继续用桌面版（或以后接服务端解析/内嵌 yt-dlp 方案）
- **无前台服务**：未接 Foreground Service + 通知，App 切后台/被系统回收时下载可能被暂停（被杀后重开会自动续传）；适合前台挂着下大文件
- **文件位置**：应用专属外部目录 `Android/data/com.lafeng.downloader/files/Download/`（Android 11+ 部分文件管理器会隐藏 Android/data，请用 USB 电脑或 `adb pull` 取）；未接 MediaStore 公共下载目录与「打开/分享」Intent
- **仅 arm64-v8a**（覆盖主流真机与 Apple Silicon 模拟器）；如需 armeabi-v7a / x86_64 加 `--target` 重打
- APK 7.3 MB（LTO + strip）；首次冷启动稍慢（WebView 初始化）

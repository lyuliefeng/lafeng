# 拉风 · Windows 版构建指南（在 Windows 电脑上执行）

> 为什么不在 Mac 上直接出 `.exe` 安装包？
> 1) Tauri 的 Windows 安装包（NSIS）官方流程需要 Windows + MSVC 工具链；Mac 交叉编译要用 `cargo-xwin`，且 Tauri 的 NSIS 打包步骤会从 GitHub Releases 下载 NSIS/插件（本机网络不可达）；
> 2) 更关键：Mac 上**无法运行 Windows exe 验证**（没有 Windows/Wine 环境），出了包也没法验收。
>
> 本机已做的准备：Rust 代码已通过 **`cargo check --target x86_64-pc-windows-msvc`**（修掉了 macOS 专属 `RunEvent::Reopen` 的跨平台编译问题，`open_url`/`reveal_in_manager` 的 Windows 分支就绪）；一键脚本 `scripts\build-windows.ps1` 已写好。

## 1. 运行环境（Windows 10/11 x64）

| 依赖 | 安装 | 备注 |
|---|---|---|
| Node.js LTS | `winget install OpenJS.NodeJS.LTS` | 构建用 |
| Rust + MSVC | https://rustup.rs ，并装 VS Build Tools 的「使用 C++ 的桌面开发」 | 构建用 |
| WebView2 Runtime | Win11 自带 / Win10 大多已有 | 应用运行依赖 |
| Python 3.10+ | `winget install Python.Python.3.12`，安装时勾选 **Add python.exe to PATH** | **运行后端必需**：应用会 `python -m dlkit serve` |
| aria2c | `scoop install aria2` 或 `choco install aria2`，或从 https://github.com/aria2/aria2/releases 解压 `aria2c.exe` 放进 PATH | 直链分段下载 |
| yt-dlp | `python -m pip install -U yt-dlp`（或 `winget install yt-dlp.yt-dlp`） | 视频站/m3u8 |
| ffmpeg | `winget install Gyan.FFmpeg` | 音视频合并 |
| huggingface_hub（`hf`） | `python -m pip install -U huggingface_hub` | 下 HuggingFace 模型（需 `hf` 在 PATH） |

> 装完在 PowerShell 里逐个确认：`python --version`、`aria2c --version`、`yt-dlp --version`、`ffmpeg -version`、`hf --help`。
> 拉风按 PATH 查找这些命令（另有常见路径兜底）；Windows 上不需要 `dl` 命令行，直接用图形界面即可。

## 2. 构建安装包

```powershell
# 在仓库的 lafeng-tauri 目录（拷到 Windows 上；需包含 renderer/、src-tauri/resources/）
cd lafeng-tauri
powershell -ExecutionPolicy Bypass -File scripts\build-windows.ps1
```

产物：`src-tauri\target\release\bundle\nsis\拉风_0.2.0_x64-setup.exe`（NSIS 安装包，当前用户安装，带开始菜单/桌面快捷方式）。
若 `npm install` 慢：`npm config set registry https://registry.npmmirror.com`。
若 tauri build 下载依赖慢，可给 cargo 配镜像（见 Rust 文档）。

## 3. 装完后的真机验收清单

- [ ] 启动「拉风」，界面出现（深/浅色跟随系统），标题栏显示「拉风」
- [ ] 侧栏「引擎体检」能输出 aria2c / yt-dlp / ffmpeg / hf 路径（缺哪个补哪个）
- [ ] 粘贴直链 → 队列出现、百分比 + MB/s 往前走 → 完成后「打开」能在资源管理器定位文件
- [ ] 粘贴视频页（如 B 站/YouTube）→ 走 yt-dlp 下载并合并 mp4
- [ ] 设置里改「保存目录/连接数」保存 → 引擎重启、队列保留
- [ ] 关闭主窗口 → 缩到右上角迷你悬浮窗，下载继续；点迷你窗回主窗
- [ ] 托盘右键「退出拉风」→ 后端进程（python）退出无残留（任务管理器确认）
- [ ] 若启动报「无法启动 Python 后端」：看 `%USERPROFILE%\.dlkit\logs\shell-backend.log`，多半是 `python` 不在 PATH

## 4. 已知差异 / 未验证项（如实说明）

- 本仓库的 Windows 安装包**尚未在真机构建与运行验证**（Mac 上只能做到目标平台类型检查）；上述清单请在 Windows PC 上走一遍，遇到问题把 `shell-backend.log` 和界面报错发来。
- 安装包**不含** Python 与下载引擎（与 macOS 版一致，依赖本机环境）；要做「双击即用」的裸机分发，需要把嵌入式 Python + aria2c/yt-dlp/ffmpeg 打进安装包（体积 +100MB 左右，且 yt-dlp/ffmpeg 的 Windows 构建大多托管在 GitHub Releases，需在 Windows 侧下载）。
- 托盘图标目前沿用黑白模板图（macOS template 图标约定），Windows 深色任务栏上可能偏暗——真机确认后若要改可换彩色 `icon.ico`。

---

## 已产出：交叉编译一次成功（2026-12-28）

> 在 macOS (arm64) 上用交叉工具链跑通了一遍，**安装包已生成**，但**尚未在 Windows 实机运行验证**。

- **产物**：`dist/拉风_0.2.0_x64-setup.exe`（同内容别名 `dist/lafeng-0.2.0-x64-setup.exe`），**1463552 字节**
  - SHA-256：`bdd973b68b7091a2b25b4146b4884c5edbb5104ecff3c85fa66cd91f4ba6bd2c`
  - 类型：`PE32 executable (GUI) Intel 80386, for MS Windows, Nullsoft Installer self-extracting archive`（NSIS 3.13，默认 x86-unicode 32 位安装器引导 64 位程序）
- **怎么跑出来的**（复现步骤）：
  1. `cargo install cargo-xwin --locked`（0.25.0）；`rustup target add x86_64-pc-windows-msvc`；Rust 侧 `RunEvent::Reopen` 已按 `#[cfg(target_os="macos")]` 隔离（否则 Windows 目标编译失败）
  2. 安装 LLVM（`/opt/homebrew/opt/llvm/bin`：`clang-cl`、`llvm-rc`、`llvm-lib`）供 cargo-xwin / tauri-build 使用；cargo-xwin 自动把 Rust 自带 `rust-lld` 链接为 `lld-link`，并下载 MSVC CRT/SDK
  3. NSIS 编译器：Homebrew 的 `makensis` 3.13（无依赖）：`brew fetch makensis --force-bottle` 后手动解包到 `/opt/homebrew/Cellar/makensis/3.13`，建 `/opt/homebrew/opt/makensis` 与 `/opt/homebrew/bin/makensis` 软链（本机 `sandbox-exec` 坏了导致 `brew install` 不能直接跑）
  4. Tauri 打包插件 `nsis_tauri_utils` v0.6.1 的 zip 直连 GitHub Releases 被断（CLI 报 `CONNECT proxy failed`），经 `ghproxy.net` 镜像取回并核对 SHA-256（`83aede92…94db96`）后放进 CLI 缓存 `~/Library/Caches/tauri/NSIS-plugins/nsis_tauri_utils-0.6.1/Plugins/`（x86-unicode/x86-ansi/amd64-unicode 三个 DLL 哈希与 bundler 源码一致），CLI 校验通过后跳过下载
  5. 构建命令：
     ```sh
     PATH="$HOME/.cargo/bin:/opt/homebrew/opt/llvm/bin:/opt/homebrew/bin:$PATH" \
     NSIS_PATH=/opt/homebrew/Cellar/makensis/3.13/bin CI=true \
     ./node_modules/.bin/tauri build --runner cargo-xwin --target x86_64-pc-windows-msvc --bundles nsis
     ```
     产物：`target/x86_64-pc-windows-msvc/release/bundle/nsis/拉风_0.2.0_x64-setup.exe`
- **已核对（静态/解包）**：
  - 安装包内用 7zz 列出 27 个条目：`lafeng.exe`（3,890,688 B）、`backend/dlkit/*.py`（8 个模块 + pyproject）、`extension/*`（含 icons 与 popup）、`uninstall.exe`、`$PLUGINSDIR/*`（NSISdl/StartMenu/System/nsDialogs/nsis_tauri_utils 等）
  - 生成的 `lafeng.exe`：`PE32+ executable (GUI) x86-64, for MS Windows`（3.7 MB，LTO/strip 后）
  - 主程序已嵌入前端（Tauri `frontendDist`），资源相对路径 `backend` / `extension` 与 `resolve_resource()` 解析逻辑一致（Windows 下 resource_dir = exe 所在目录）
- **未验证 / 风险（如实说）**：
  - **没在 Windows 上装过、跑过**——这是本机 macOS 能做的极限；首次真机运行请按上面清单走
  - 安装包**未签名**：Windows SmartScreen 会提示「未知发布者」，需「更多信息 → 仍要运行」
  - **运行时依赖**（未打进安装包）：Python 3.10+（`python` 在 PATH）、aria2c、yt-dlp、ffmpeg、hf（见上表）；缺 Python 时启动会弹「无法启动 Python 后端」并写日志 `%USERPROFILE%\.dlkit\logs\shell-backend.log`
  - WebView2 Runtime：Win11 自带；Win10 若引导失败需装 Evergreen Runtime
  - 托盘图标沿用黑白模板图，Windows 深色任务栏可能偏暗；迷你窗透明窗口在 Windows 上的毛玻璃效果未验证


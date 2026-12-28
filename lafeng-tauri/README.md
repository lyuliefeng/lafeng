# 拉风 · Tauri 2 版（0.2.0）

第二代壳。界面换成了新的设计系统，壳从 Electron 换成 **Tauri 2（Rust + 系统 WebView）**，与参照物 tdmfast 同一技术路线，但无激活码、无广告、无会员。

- **dmg 1.8 MB / .app 3.9 MB**（Electron 版：116 MB / 259 MB）
- macOS 上走 **WKWebView**（和 Safari 同引擎），不再自带 Chromium；Rust 主进程约 3.5 MB
- 渲染层（HTML / CSS / JS）与 Electron 版**完全同一份**：`../lafeng/renderer` 同步过来，通过 `bridge.js` 把 `window.__TAURI__` 适配成同一套 `window.lafeng` 接口
- 后端仍是 `dlkit` 守护进程（Python 标准库），随包放在 `拉风.app/Contents/Resources/backend`，队列/配置共用一个 `~/.dlkit`

## 新功能（2026-12-28 迭代）

| 能力 | 实现 |
|---|---|
| **HF 大模型实时进度 / 速度 / ETA** | daemon 每 tick 按任务输出目录字节增量（含 `.cache/*.incomplete`）更新 `downloaded / speed / eta / progress`，期望总大小由 `hf_expected_total()` 在派发时后台向 Hub / 镜像 API 预取；面板卡片实时显示 `37% · 2.5 GB / 6.7 GB · ⚡ 12.0 MB/s · 剩 5:50`，无总量时退化为「已下载 N + 速度」 |
| **右上角迷你悬浮窗 + 后台常驻** | 点标题栏右侧 ◫ 按钮，或直接关主窗，即缩成屏幕右上角 **300×64** 置顶无边框圆角小条：任务标题 / 百分比 / 进度条 / 速度（多任务速度求和，暂停琥珀色、未知长度流动条）；点一下恢复主窗。托盘菜单新增「迷你悬浮窗（右上角）」；程序常驻后台只由托盘「退出拉风」/⌘Q 结束，Dock 点击（Reopen）也会拉回主窗 |

<p align="center"><img src="docs/screenshot-mini.png" width="420" alt="Tauri 迷你悬浮窗（实机截屏）"> <img src="docs/screenshot-mini-electron.png" width="300" alt="迷你窗（Electron 渲染）"></p>

![主界面·浅色](docs/screenshot-main.png)

<p align="center">
  <img src="docs/screenshot-main-dark.png" width="640" alt="深色模式"> <img src="docs/screenshot-settings.png" width="640" alt="设置">
</p>

## 界面重做了什么（对照旧版）

| 旧版（v0.1 Electron 壳） | 新版（设计系统 + Tauri 壳） |
|---|---|
| 米黄纸感 + 墨绿，手写感重 | 中性瓷白画布 / 深灰暗色，**自动跟随系统深浅色**；青黛只作强调色 |
| 52px 空白让位标题栏 | macOS `hiddenInset/Overlay` 统一标题栏（居中「拉风」+ 红绿灯），侧栏 `vibrancy` 毛玻璃材质（Tauri windowEffects / Electron vibrancy） |
| Unicode 字符当图标 | 统一 24 格线性 SVG 图标（内联 symbol，无外链） |
| 卡片方框 + 文本按钮 | 胶囊状态（带呼吸点）、渐变进度条（运行中流光 / 未知长度流光 / 暂停琥珀 / 完成绿 / 失败红）、右侧主操作胶囊 + 圆形图标按钮（tooltip） |
| 侧栏导航光秃秃 | 分组标签 + 图标 + 计数，选中态 accent 软底 |
| 批量粘贴是顶部文字链 | 顶栏「批量粘贴」按钮 + 展开面板，⌘/Ctrl+Enter 提交 |
| 设置是竖排表单 | macOS 风格分组列表：分段控件（连接 4/8/16、并行 1/2/3/5、画质三档）、开关、路径选择按钮 |
| 空状态一行灰字 | 图形徽章 + 标题/说明 + 可点示例链接（点一下填进输入框） |
| 固定浅色模态 + 遮罩 | 毛玻璃遮罩 + 弹入动画；含 `prefers-reduced-motion` 降级 |
| — | 底部状态栏：引擎/端口、保存目录、队列与并行数；换窗焦点自动回输入框 |

截图：`docs/screenshot-{main,main-dark,settings,empty,doctor}.png`（Electron 渲染层与 Tauri 同一份代码；Tauri 窗口外观另经实机截屏确认：红绿灯 Overlay 标题栏 + 托盘 + 毛玻璃侧栏）。

## 直接用

- 安装镜像：`dist/lafeng-0.2.0-arm64.dmg`（1.8 MB，`hdiutil verify` VALID）
- 应用本体：`src-tauri/target/release/bundle/macos/拉风.app`（3.9 MB，ad-hoc 签名；无 Developer ID 未公证，首次右键 → 打开）
- 运行前提与 Electron 版一致：本机已有 Python 3.9+、`aria2c`/`yt-dlp`（`~/.local/share/dlkit/runtime`）、`ffmpeg`、`hf`；数据复用 `~/.dlkit`
- 设置 / 队列 / 托盘 / 浏览器扩展与 Electron 版行为相同（扩展在 `拉风.app/Contents/Resources/extension`，侧栏「打开扩展文件夹」直达）

## 和参照物 tdmfast 的对照（实测）

| | 拉风 Tauri 0.2.0 | tdmfast 5.0.3 | 拉风 Electron 0.1.0 |
|---|---|---|---|
| 壳 | Tauri 2.13 / tauri-runtime-wry 2.14 | Tauri 2.12.3 / wry 0.57 | Electron 45.8.2 |
| WebView | 系统 WKWebView | 系统 WKWebView | 自带 Chromium |
| 架构 | arm64 | Universal（x86_64 + arm64） | arm64 |
| dmg / app | **1.8 MB / 3.9 MB** | 6.7 MB / 12 MB | 116 MB / 259 MB |
| 签名 | ad-hoc | Developer ID + 已公证 | 无 |
| 前端 | 原生 HTML/CSS/JS（共享渲染层） | React（嵌在二进制） | 同左（共享） |
| 激活/付费 | 无 | 激活码 / 会员 / 推广联盟 | 无 |

体积差异来源：系统 WebView 复用（不打包浏览器）、前端无框架运行时、Rust `opt-level="s" + lto + strip`。  
注：也只带了 arm64；要 Universal 需 `rustup target add x86_64-apple-darwin` 后 `tauri build --target universal-apple-darwin`。

## 架构 / 与 Electron 版的分工

```
lafeng-tauri/
├── renderer/                 # 从 ../lafeng/renderer 同步（同一份前端 + bridge.js）
├── src-tauri/
│   ├── src/main.rs           # Rust 壳：托管后端 / invoke 命令 / 托盘 / 菜单 / 单实例 / 测试钩子
│   ├── tauri.conf.json       # 窗口（Overlay 标题栏 + sidebar 玻璃）、资源映射、CSP、bundle
│   ├── capabilities/default.json
│   ├── resources/backend/    # ← ../dlkit/dlkit（Python 守护进程，运行时 Resources/backend）
│   ├── resources/extension/  # ← ../lafeng/extension（MV3 嗅探扩展）
│   ├── assets/trayTemplate@2x.png
│   └── icons/                # tauri icon ../lafeng/build/icon.png 生成
├── scripts/
│   ├── sync.sh               # 同步 renderer / backend / extension / 托盘图标
│   └── make_dmg.sh           # macOS 27 下自建 dmg（绕过 Tauri bundle_dmg.sh 的 hdiutil 解析问题）
└── dist/lafeng-0.2.0-arm64.dmg
```

**渲染层一套接口，两个壳**：`renderer/bridge.js` 在检测到 `window.__TAURI__` 时注入与 Electron preload 同名的 `window.lafeng`（info / api / saveConfig / chooseDir / openPath / reveal / revealExtension / openExternal / doctor / trayStatus / quit），`app.js` 无需感知壳的类型。Rust 侧逐一实现同名命令：

| 命令 | 作用 |
|---|---|
| `app_info` | 版本（0.2.0）、端口、配置、扩展/日志路径、`shell: "tauri"` |
| `api_request` | 把 `GET/POST/DELETE /api/...` 用 ureq 打到 `127.0.0.1:<port>`，返回 `{status,data}`（绕开 WebView 跨域） |
| `config_save` | 合并写入 `~/.dlkit/config.json` → 停旧后端（自有或外部）→ 拉起新后端 → 返回新端口与配置 |
| `choose_dir` | 原生选目录（`tauri-plugin-dialog` 回调 + 阻塞线程接收） |
| `open_path` / `reveal_path` / `extension_reveal` / `open_external` | 打开文件/目录、Finder 定位（`open -R`）、开扩展目录、仅放行 http(s) 外链 |
| `engine_doctor` | 跑 `python -m dlkit doctor` 返回原文 |
| `tray_status` / `app_quit` | 更新托盘 tooltip；退出（走 `RunEvent` 清理） |
| `dev_report` | 仅测试钩子回报任务 JSON |
| `enter_mini` / `exit_mini` | 缩进 / 恢复右上角迷你悬浮窗（主窗 ↔ mini 窗口，按主屏尺寸定位） |

**后端生命周期**：`setup()` 读配置端口 → 探活（已有外部 `dl serve` 则只附着，不杀）→ 否则按 `LAFENG_PYTHON` → PATH → `/opt/homebrew/bin` → `/usr/local/bin` → `/usr/bin` 找 `python3`，`cwd=Resources/backend`、`PYTHONPATH` 指过去、stdout/stderr 追加 `~/.dlkit/logs/shell-backend.log` → 轮询 `/api/health`（最多 20s，子进程提前退出会把日志尾巴带进错误）。关窗 `CloseRequested` 拦截成隐藏；托盘「退出」/⌘Q 触发 `RunEvent::ExitRequested` → `stop_owned()`（POST `/api/shutdown` → 等子进程 → 超时才 kill）；外部附着时不杀外部后端。

## 开发 / 重新打包

```sh
cd lafeng-tauri
npm_config_registry=https://registry.npmmirror.com npm install    # @tauri-apps/cli 2.13.1
sh scripts/sync.sh                                               # 同步前端/后端/扩展/托盘图
PATH="$HOME/.cargo/bin:$PATH" ./node_modules/.bin/tauri build --bundles app
sh scripts/make_dmg.sh                                           # → dist/lafeng-0.2.0-arm64.dmg
# 调试：PATH="$HOME/.cargo/bin:$PATH" ./node_modules/.bin/tauri dev
```

环境备注（本机实测踩过的）：

- **工具链**：`/opt/homebrew/bin/rustc` 是 1.95，Tauri 2.13 依赖（`cargo-platform 0.3.5` 等）要求 ≥1.97；`rustup update stable` 升到 1.101 后，构建时记得把 `~/.cargo/bin` 放到 PATH 前面。
- **dmg**：`tauri build` 默认打包在 macOS 27 会因 `hdiutil` 弃用警告让自带 `bundle_dmg.sh` 的 grep 炸掉（`bad regex '/dev/disk6s'`）；用 `--bundles app` + `scripts/make_dmg.sh`。
- **配置 schema**：`tauri.conf.json` 里 `titleBarStyle: Overlay` + `hiddenTitle` + `windowEffects: {effects:["sidebar"]}` + `backgroundColor: "#00000000"`；`withGlobalTauri: true` 让无打包器的原生前端可直接用 `window.__TAURI__`。
- **测试钩子**（环境变量触发，日常无效）：`LAFENG_TEST_URL=<链接>` 自动填入并提交后由 `dev_report` 打印任务 JSON；`LAFENG_TEST_DELAY` / `LAFENG_TEST_WAIT` 控制等待；`LAFENG_TEST_SAVE_JSON='{...}'` 触发一次 `config_save` 并回报结果；`LAFENG_TEST_MINI=<毫秒>` 延时进入迷你悬浮窗（实机测试）；`LAFENG_TEST_EVAL=<JS>`（+`LAFENG_TEST_EVAL_DELAY`）在打包后的应用里延时执行任意 JS 探针（结果经 `dev_report` 打到 stdout）。
- **迷你窗的 macOS 细节**：透明无边框窗需要 `tauri` feature `macos-private-api` + `tauri.conf.json` 的 `app.macOSPrivateApi: true`；第二个窗口在 `app.windows` 声明（`label: mini`, `url: mini.html`, `transparent`, `alwaysOnTop`, `decorations:false`, `acceptFirstMouse:true`, `visible:false`），能力文件 `windows` 加 `mini`；关主窗 `CloseRequested → prevent_close + enter_mini_impl`；`RunEvent::Reopen`、托盘与迷你窗点击都走 `show_main` 并隐藏迷你窗；定位用 `primary_monitor()` 逻辑尺寸：`x = 屏宽 − 300 − 14, y = 40`。
- 说明：Tauri 的 WKWebView 没有 Electron `capturePage` 式的离屏截图，所以界面四态截图用同一份渲染层在 Electron 里截；Tauri 窗口外观用系统截屏确认过（标题栏红绿灯/居中标题、深色主题、毛玻璃侧栏、toast 均正常）。

## 验收记录（本机实测）

- **debug 实机**：窗口正常绘制（系统截屏确认），托盘/菜单创建无报错；经 `window.lafeng` → invoke → mock 后端提交成功并回读 7 条任务
- **release 包（最小 PATH=/usr/bin:/bin 模拟 Finder 启动）**：`Resources/backend` 用 `/usr/bin/python3` 3.9.6 拉起 → 界面提交 `test.bin`（3 MB）→ aria2c 下完 → 任务 JSON `done` + `file_path` 正确 → sha256 `1c3c65f4…46ae` 与预期一致 → 退出后无残留后端
- **设置保存重启**（`LAFENG_TEST_SAVE_JSON='{"max_concurrent":2,"save_dir":"…/save2"}'`）：返回 `ok=true`，`config.json` 写入且保留 `connections=16` 等其它字段，新 `save_dir` 被新后端建出，旧子进程退出、无孤儿
- **dmg**：`dist/lafeng-0.2.0-arm64.dmg` 1.8 MB，`hdiutil verify` checksum VALID；`拉风.app` 3.84 MiB，ad-hoc 签名，`Resources/{backend,extension}` 路径正确
- **dlkit 后端回归**：18 单测 + 32 项端到端仍全绿；为满足壳的重启体验把 aria2 停机等待从 5s 缩到 1s 再 SIGTERM，退出耗时 4.8s → 2.6s

### 追加验收（HF 实时进度 + 迷你窗）

- **HF 字节级进度**：`sum_hf_sizes` / `dir_size` 单测补齐（28 项全绿）；临时 `DLKIT_HOME` 实测 `hf://hf-internal-testing/tiny-random-bert`：API 依次读到 `running 3.6% → 5.4% → 42.6% → 79.8% → done 100%`，`total=28,183,891`（Hub API 预取成功）、`speed` 峰值 **12.25 MiB/s**、ETA 正常；界面卡片实测显示 `37% · 2.5 GB / 6.7 GB · ⚡ 12.0 MB/s · 剩 5:50`（`docs/screenshot-main.png`）
- **Tauri 迷你窗实机**：debug 运行 + `LAFENG_TEST_URL=…/slow.bin` + `LAFENG_TEST_MINI=6500`，`[dev] enter_mini -> true`；系统整屏截屏裁剪确认右上角悬浮小条：`slow.bin`、`34% · 325 KB/s`、进度条、圆角卡片贴合主屏右缘（`docs/screenshot-mini.png`）
- **Electron 迷你窗**：`LAFENG_TEST_MINI=1600` 实测 `enterMini -> true`、主窗隐藏、`miniWin.webContents.capturePage()` 截图显示 `2 个任务下载中 · Qw… 37% · 17.0 MB/s`（多任务速度求和）
- 产物：Tauri app 3.86 MiB / dmg 1.9 MB 重打并覆盖 `/Applications/拉风.app`；Electron dmg 116 MB 重打；真实守护进程已用新代码重启（`/usr/bin/python3` + 干净环境），队列保留

### 修复：Tauri 窗口无法用鼠标拖动（2026-12-28）

- 原因：顶部 38px 拖拽条 `-webkit-app-region: drag` 是 Chromium 专有属性，**WKWebView 不认**；Tauri 窗口改用注入脚本识别的 `data-tauri-drag-region` 属性。原来只有 Electron 能拖，Tauri 版拖不动。
- 修法：`renderer/index.html` 的 `.dragbar` 加 `data-tauri-drag-region`（Electron 照旧走 CSS，互不影响）；`capabilities/default.json` 追加 `core:window:allow-start-dragging` 与 `core:window:allow-internal-toggle-maximize`（Tauri 2 的 `core:default` 不含这两条，不声明会被 ACL 拒绝）；主窗 `dragDropEnabled: false` 让前端 HTML5 拖放（把链接/文字拖进输入框）也能用。
- 行为：按住窗口最顶部 38px 空白条拖动即可移动；双击该区域缩放/最大化；空白区包含左侧红绿灯旁与中间「拉风」标题栏。
- **打包后实测（`/Applications/拉风.app`，与 dmg 内二进制 sha256 一致 `cca9bf53…`）**：加 `LAFENG_TEST_EVAL` 打包态探针钩子，在安装包的 WKWebView 里跑 JS：
  - `.dragbar` 存在、`data-tauri-drag-region=""`、`display:block`、`getBoundingClientRect()=[0,0,1140,38]`、`elementFromPoint(300,12)=DIV.dragbar`、`body.darwin=true`；
  - `__TAURI_INTERNALS__.invoke('plugin:window|start_dragging')` 与 `internal_toggle_maximize` 直调均 **resolved**（ACL 放行，非 rejected）；
  - 对 `.dragbar` 派发合成 `mousedown/mouseup(detail=2)`（不拦截，走真实原生调用）：`is_maximized` 从 **true → false**（前一次双击已把它最大化），即打包应用里注入的 drag.js 确实识别了拖拽区并驱动了真实 NSWindow 命令；`invoke` 属性不可写导致 spy 不了，改用 `is_maximized` 状态变化坐实；
  - `strings lafeng` 可搜到内嵌 `allow-start-dragging` 与 4 处 `data-tauri-drag-region`。
  - 局限：macOS 辅助功能未授权（`AXIsProcessTrusted=False`），Quartz CGEvent 无法合成「按住鼠标移动」的真实 OS 级拖拽做位移断言；上述已覆盖 事件→drag.js→IPC/ACL→原生窗口动作 全链路，最终手感需人工按住顶部 38px 拖动确认。

## 平台支持与打包

| 平台 | 状态 | 产物 / 说明 |
|---|---|---|
| macOS (arm64) | ✅ 已构建并真机验证 | `dist/lafeng-0.2.0-arm64.dmg`（1.9 MB）/ `dist/拉风.app`；`/Applications/拉风.app` |
| Windows (x64) | 🟢 已交叉编译出安装包（未在 Windows 实机运行验证） | `dist/拉风_0.2.0_x64-setup.exe`（1.39 MiB，NSIS，未签名；内含 `lafeng.exe` + `backend` + `extension`，7zz 解包核对 27 项）。构建：cargo-xwin + LLVM + makensis 3.13 + nsis_tauri_utils 缓存，详见 `docs/WINDOWS.md`；真机依赖 Python + 引擎，需在 Windows 上跑验收清单 |
| Android (arm64-v8a) | 🟢 精简原生直链版（A 方案）已实现并在模拟器实测 | `dist/lafeng-0.2.0-android-arm64.apk`（7.3 MB，已签名）。Rust 原生下载引擎（4 段 Range 并发 / 续传 / 暂停继续 / 取消重试删除 / 实时进度速度）；不支持的视频站与 HF 仓库会明确报错引导用桌面版。工具链搭建、构建签名命令、模拟器真机验证记录与边界见 `docs/ANDROID.md`；截图 `docs/screenshot-android-*.png` |

## 已知边界

- **仅 arm64、ad-hoc 签名未公证**：本机自用无需处理；分发需 Developer ID 签名 + 公证，Universal 需加 x86_64 target
- **不捆绑 Python 与下载引擎**：沿用本机已就绪的 `dlkit` 运行时（跟 Electron 版一样）；裸机需按主 README 补依赖
- **macOS 27 自带 dmg 打包脚本不兼容**：已用 `make_dmg.sh` 绕过；Linux/Windows 的 Tauri bundle 未在本机验证（Windows 需在 Windows 上 `tauri build`，Rust 侧平台分支已写好）
- 继承 `dlkit` 的全部边界：aria2 单服务器 16 连接、暂停仅直链、不碰 DRM、HF 走镜像（本机 `hf.co` 不通）
- 不做自动更新 / 崩溃上报；托盘「关窗即隐藏」固定行为

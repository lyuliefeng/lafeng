# 拉风 · Electron 版（0.1.0）

第一代壳：**Electron 45 + 自研渲染层**。界面在 2026-12-27 做了整体重设计（见下），壳本身仍是 Electron。
**新一代 Tauri 2 壳（0.2.0，dmg 仅 1.8 MB）在隔壁 `../lafeng-tauri/`，两边共用同一份渲染层**，日常使用推荐 Tauri 版；本工程保留作对照与兜底（Chromium 渲染，CSS/JS 行为最可控）。

![主界面·浅色](docs/screenshot-main.png)

<p align="center">
  <img src="docs/screenshot-main-dark.png" width="640" alt="深色模式"> <img src="docs/screenshot-settings.png" width="640" alt="设置">
</p>

## 新版界面（重设计后）

- **主题**：中性瓷白 / 深灰双色，**跟随系统自动切换**（`prefers-color-scheme`），去掉旧版米黄纸感
- **原生感**：macOS `hiddenInset` + `vibrancy: 'sidebar'` 毛玻璃侧栏，居中细标题栏；非 mac 保留原生边框
- **图标**：内联 24 格线性 SVG symbol，无外链、无字体
- **导航**：分组标签 + 图标 + 计数；选中态青黛软底
- **输入**：大号 composer（链接图标 / 回车收下 / 箭头按钮 / 聚焦光晕），下方三枚能力提示胶囊；顶栏「批量粘贴」展开多行面板
- **任务卡**：按类型分色的图标徽章；胶囊状态带呼吸点；渐变进度条（运行中流光、未知长度流动条、暂停琥珀、完成绿、失败红）；速度/ETA 带小图标；产物路径可点直接定位；右侧主操作胶囊 + 圆形图标按钮（带 tooltip）
- **空状态**：图形徽章 + 引导 + 可点示例链接（`hf://sshleifer/tiny-gpt2` 等，点一下填进输入框）
- **设置**：macOS 风格分组列表——分段控件（连接 4/8/16、并行 1/2/3/5、画质 最高/1080p/仅音频）、开关、目录选择；保存后自动重启引擎并保留队列
- **体检 / 批量 / toast / 状态栏**：统一新设计；`prefers-reduced-motion` 下降级动画

截图：`docs/screenshot-{main,main-dark,settings,empty,doctor}.png`、`docs/screenshot-packaged.png`（打包后的 Electron 实机）。

## 产物

- `dist/lafeng-0.1.0-arm64.dmg`（116 MB，新界面重打；`hdiutil verify` VALID）
- `dist/mac-arm64/拉风.app`（259 MB，未签名，首次右键 → 打开）
- 与 Tauri 版共用：`~/.dlkit`（队列/配置/日志）、`dlkit` 后端、`extension/` 嗅探扩展

**运行前提**：Python 3.9+、本机 `~/.local/share/dlkit/runtime`（aria2c/yt-dlp）、`ffmpeg`、`hf`；都有则 dmg 拖进 Applications 即用。

## 功能清单（两版一致）

- 自动分流：视频页 / m3u8·mpd → yt-dlp(+ffmpeg)，直链 → aria2c 16 连接分段续传，`hf://` 或 huggingface 链接 → `hf download`（镜像开关）
- SQLite 队列：并发控制、暂停/继续（直链）、取消、重试、删除、打开产物/定位 Finder
- 托盘常驻：关窗缩托盘、菜单栏图标右键「显示 / 打开保存目录 / 退出」；⌘Q 优雅停后端
- 浏览器嗅探扩展（`extension/`，MV3）：页内右下角悬浮「拉风下载」按钮 + 弹窗媒体流列表（HLS/DASH/MP4/音频，忽略 .ts）
- 设置写入 `~/.dlkit/config.json` 后自动重启引擎（停旧 → 探活 → 拉起新 → 切端口）
- 引擎体检（`python -m dlkit doctor` 原文）、单实例、拖文本入窗
- **HF 大模型实时进度 / 速度 / ETA**：daemon 按目录字节增量 + Hub API 总大小，卡片显示 `37% · 2.5 GB / 6.7 GB · ⚡ 12.0 MB/s · 剩 5:50`
- **右上角迷你悬浮窗**：点标题栏 ◫ 或关主窗即缩为屏幕右上角 300×64 置顶小条（任务名 / 百分比 / 进度条 / 速度），点一下回主窗；后台常驻

## 开发 / 打包

```sh
cd lafeng
ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/ \
npm_config_registry=https://registry.npmmirror.com npm install   # 已装；electron 二进制缺失时补 node node_modules/electron/install.js
npm run icons        # 生成 build/icon.icns、assets/*、renderer/assets/icon-256.png、extension/icons
npm start            # 开发运行（本机需 env -u ELECTRON_RUN_AS_NODE -u NODE_OPTIONS + --no-sandbox）
npm run dist:mac     # → dist/lafeng-0.1.0-arm64.dmg（electron-builder，镜像已配 yml）
```

- 壳入口 `main.js`（BrowserWindow `vibrancy:'sidebar'`、`nativeTheme`、IPC：`api:request / app:info / config:save / config:chooseDir / task:openPath / shell:reveal / extension:reveal / shell:openExternal / engine:doctor / tray:status / app:quit`）
- `preload.js`：contextBridge 暴露 `window.lafeng`，并在 DOM 就绪时给 `<html>` 加 `darwin`/`vibrancy` class；`renderer/bridge.js` 是同一接口的 Tauri 实现（Electron 下自动跳过）
- 测试钩子（环境变量）：`LAFENG_TEST_URL`、`LAFENG_TEST_WAIT`、`LAFENG_SHOT`、`LAFENG_SHOT_DELAY`、`LAFENG_SHOT_VIEW=settings|doctor|multi`、`LAFENG_THEME=light|dark`、`LAFENG_USER_DATA`（隔离 profile，避免与已开实例抢单实例锁）、`LAFENG_TEST_MINI`+`LAFENG_MINI_SHOT`（迷你窗截图）

## 验收记录

- 新界面四态（列表浅/深色、设置、空状态、体检、批量）逐张截图核对，`node --check` 全部脚本通过
- **重打包后 Electron 实机**（最小 PATH）：界面提交 `test.bin` → 后端下载完成 → sha256 `1c3c65f4…46ae` 一致 → 截图 `docs/screenshot-packaged.png` → 退出无残留；重打后 dmg 覆盖为 20:21 产物
- 后端 dlkit：18 单测 + 32 项端到端全绿（`../dlkit/README.md`）
- 此前 Electron 版已实测：HF 最小模型 `sshleifer/tiny-gpt2` 经镜像 6.4 s 下完 9 文件；扩展后台逻辑（嗅探/去重/投递/清空）通过

## 已知边界

- 未签名未公证（首次右键打开）；arm64 only
- 体积大（自带 Chromium）：dmg 116 MB / app 259 MB —— 这是换 Tauri 版的直接原因
- 本机 `sandbox-exec` 全局不可用：从受限终端启动 Electron 必须 `--no-sandbox`（Finder 双击不受影响）
- 继承 `dlkit` 边界：aria2 单服务器 16 连接上限、暂停仅直链、不碰 DRM、HF 本机需走镜像
- 扩展未上架，手动加载；仅 Chromium 系（MV3）

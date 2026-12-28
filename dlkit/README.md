# dlkit · 个人下载台

把「多线程下载器」那层收费壳拆掉，用现成的开源件拼回一条自己的流水线：
**aria2c**（分段加速 / 续传 / 暂停）· **yt-dlp**（1800+ 站点视频 + m3u8/mpd）· **ffmpeg**（合轨 / 转码）· **hf download**（HuggingFace 大模型）。

零第三方 Python 依赖（纯标准库），一份 SQLite 任务队列，命令行与本地面板共用。

> 想要带窗口、托盘、浏览器嗅探扩展的桌面壳？同工作区有两代壳，共用同一个 `~/.dlkit` 队列与同一份新界面：`../lafeng`（Electron 45，`dist/lafeng-0.1.0-arm64.dmg`，116 MB）与 `../lafeng-tauri`（Tauri 2 / Rust，`dist/lafeng-0.2.0-arm64.dmg`，**1.8 MB**，推荐）。

```
dl get  <链接>      # 前台直接下
dl add  <链接>      # 入队，自动拉起后台守护进程
dl open             # 打开本地面板（http://127.0.0.1:18765）
dl list / doctor    # 看队列 / 体检
```

## 功能对照

| 能力 | dlkit 的实现 |
|---|---|
| 多线程分段、断点续传、重名自动改名 | aria2c（`--split` / `--max-connection-per-server` / `--continue`） |
| 视频站解析、自动挑最高画质、合轨 | yt-dlp（`-f bv*+ba/b` + `--merge-output-format mp4`，ffmpeg 合轨） |
| m3u8 / mpd / AES-128 流 | yt-dlp + ffmpeg（自动处理 HLS 分片） |
| HuggingFace 上百 GB 模型 / 数据集 | `hf download`（可选 `HF_HUB_ENABLE_HF_TRANSFER`、hf-mirror） |
| 排队、并发控制、暂停/继续、取消、重试 | SQLite 队列 + 守护进程调度（本地面板点按钮即可） |
| HF 任务实时进度 / 速度 / ETA | 守护进程每 tick 统计输出目录字节增量（含 `.cache/*.incomplete`）写回 `downloaded / speed / eta / progress`；期望总量由 `hf_expected_total()` 向 Hub（或镜像）API 预取，取不到就退化为「已下载 N + 速度」 |
| 浏览器里点一下下载 | 暂无嗅探插件；把视频页链接直接贴进面板/CLI 效果一样（yt-dlp 逐页解析） |

## 安装

常规路径（Homebrew）：

```sh
brew install aria2 yt-dlp ffmpeg      # 装完确认：dl doctor
```

HuggingFace 任务需要 `hf` 命令（`huggingface_hub` 自带）。`dl doctor` 会去 PATH 以及常见 conda 环境的 `envs/*/bin/hf` 里自动找；找不到就 `pip install -U huggingface_hub`，或在 `~/.dlkit/config.json` 里把 `hf_bin` 写成绝对路径。

**本机现状（2026-12-27 部署时记录）**：

- 本机 `sandbox-exec` 被系统拒绝（`sandbox_apply: Operation not permitted`），Homebrew 解包阶段一律失败，所以 `aria2c` / `yt-dlp` 没有走 brew，而是从 conda-forge 装进独立运行时 `~/.local/share/dlkit/runtime/bin/`（aria2 1.37.0、yt-dlp 2026.12.12），`dl` 会自动找到它。以后 brew 恢复正常或想换版本，直接 `brew install` 即可，探测顺序是：配置 → PATH → 该运行时目录 → `/opt/homebrew/bin`。
- 本机 `huggingface.co` 直连超时、`hf-mirror.com` 可达，因此 `~/.dlkit/config.json` 里已设 `"hf_mirror": true`（等价于 `HF_ENDPOINT=https://hf-mirror.com`）；换成能直连的网络时可以改回 `false`。
- `ffmpeg` 与 `hf` 用系统已有的（`/opt/homebrew/bin/ffmpeg`、cutclaw 环境里的 `hf`）。

挂到 PATH：

```sh
./install.sh          # 链接 dl 到 /opt/homebrew/bin 或 ~/.local/bin，并自检依赖
dl doctor
```

不想装也行，直接 `./bin/dl doctor`（启动器会自己找到仓库里的源码）。

## 用法

### 1. 临时下一个

```sh
dl get "https://example.com/big.iso"
dl get "https://www.bilibili.com/video/BVxxxx"
dl get "https://huggingface.co/Qwen/Qwen3-8B"
```

按链接自动分流，前台进度直接打屏。`dl route <链接>` 可以只看分流结果和理由。

### 2. 丢进队列，面板里管

```sh
dl add "链接1" "链接2" ...      # 自动拉起守护进程（dl serve）
dl open                        # 打开 http://127.0.0.1:18765
dl list                        # 终端看进度
```

面板：多行粘贴链接 → 「收下任务」；每个任务有进度条、速度、ETA，按钮随状态变化（暂停/继续仅直链；取消；已结束的可重试、删除）。关掉浏览器页面任务照跑，进程由守护进程托管。

### 3. 前台跑守护进程（调试）

```sh
dl serve                       # Ctrl+C 停；未完成任务下次自动续跑
dl serve --port 18800
```

日志：`~/.dlkit/logs/`（`daemon.log`、`aria2.log`、每个子进程任务一份 `task-<id>.log`）。

### 命令一览

| 命令 | 作用 |
|---|---|
| `dl doctor` | 引擎版本、目录可写、守护进程状态、队列概览 |
| `dl route URL...` | 只看分流 |
| `dl get URL...` | 前台下载（不走队列） |
| `dl add URL...` | 入队（守护进程没跑会自动拉起） |
| `dl list` | 队列列表 |
| `dl serve [--port N]` | 前台守护进程 + 面板 |
| `dl open` | 打开面板 |
| `dl stop` | 停止后台守护进程（未完成任务退回排队，下次 `dl serve` 续跑） |
| `dl cancel / pause / resume / retry / rm ID...` | 任务操作（暂停只对直链生效；`rm` 只删已结束任务） |

## 测试与验收

```sh
PYTHONPATH=. python3 -m unittest discover -s tests   # 18 个单测：分流规则 + 队列状态机
python3 tests/e2e.py                                 # 32 项端到端：真实 aria2c / yt-dlp / 守护进程 / 面板 API
```

`tests/e2e.py` 会自己起一个本地 fixture server（支持 Range 的 3 MB 文件 + 涓流文件 + ffmpeg 现场生成的测试 mp4），用随机空闲端口和临时 `DLKIT_HOME` 跑完整流程，不碰真实队列和下载目录。覆盖：前台 `dl get` 校验 sha256；入队 → 并发派发 → 进度/速度/ETA；暂停冻结 → 继续；取消 → gid 回收；重试/删除的状态机拒绝；yt-dlp 子进程下载与 `DLKITPROG` 进度模板；404 直链置 failed；`dl stop` 优雅退出与重启续跑。HF 链路单独用真仓库实测过（`hf://hf-internal-testing/tiny-random-bert`，走镜像 10 个文件全部落地，守护进程内进度由 tqdm 解析到 1.0）。

## 分流规则

| 链接长相 | 路由 | 引擎 |
|---|---|---|
| `huggingface.co/<owner>/<repo>`、`datasets/...`、`tree/<rev>/<path>`、`hf://owner/repo`、`hf-mirror.com/...` | `hf` | `hf download --repo-type ... --local-dir <保存目录>/hf/<repo名>` |
| HF 的 `resolve/`、`blob/` 单文件直链 | `direct` | aria2c 分段 |
| YouTube / B站 / X / TikTok / Reddit / Vimeo / Twitch / 抖音 / 微博 … 及子域 | `video` | yt-dlp |
| 路径以 `.m3u8` / `.mpd` 结尾 | `video` | yt-dlp + ffmpeg |
| 其余 http(s) 链接 | `direct` | aria2c |

## 配置 `~/.dlkit/config.json`

首次运行自动生成，改完重启守护进程生效（`dl` 会读它）。

| 字段 | 默认 | 说明 |
|---|---|---|
| `save_dir` | `~/Downloads/dlkit` | 保存目录（HF 在其下 `hf/<repo名>`） |
| `connections` | `16` | 每服务器连接/分段数，1–16（aria2 硬上限 16） |
| `min_split_size` | `1M` | 小于该尺寸不分段 |
| `max_concurrent` | `3` | 同时进行的任务数（aria2 + 子进程合计） |
| `web_host` / `web_port` | `127.0.0.1` / `18765` | 面板只监听本机 |
| `rpc_port` | `16800` | aria2 RPC 端口（只监听 127.0.0.1 + 随机密钥） |
| `video_format` | `bv*+ba/b` | yt-dlp 格式串（如 `bv*[height<=1080]+ba/b`） |
| `audio_only` | `false` | 只抽音频为 mp3 |
| `hf_mirror` | `false` | 走 `HF_ENDPOINT=https://hf-mirror.com` |
| `hf_transfer` | `false` | 检测到 `hf_transfer` 已装才启用加速 |
| `aria2c_bin` 等 | 空 | 留空自动探测；找不到时手动填绝对路径 |

数据都在 `DLKIT_HOME`（默认 `~/.dlkit`）：`config.json`、`tasks.db`、`logs/`。换目录：`DLKIT_HOME=/path ./bin/dl ...`。

## 目录结构

```
dlkit/
├── bin/dl                 # 启动器（不装也能跑）
├── install.sh             # 链接到 PATH + 依赖自检
├── pyproject.toml         # 可选 pip install -e .
├── dlkit/
│   ├── cli.py             # 命令行
│   ├── config.py          # 配置
│   ├── router.py          # 链接分流
│   ├── engines.py         # 拼 aria2c / yt-dlp / hf 命令
│   ├── tasks.py           # SQLite 队列
│   ├── daemon.py          # 守护进程：aria2 RPC + 调度循环
│   └── webui.py           # 本地面板（内嵌单页）
└── tests/                 # 单测：PYTHONPATH=. python3 -m unittest discover -s tests
```

## 常见问题（2026-12-27 实测补充）

- **YouTube 报 `CERTIFICATE_VERIFY_FAILED / unable to get local issuer certificate`**：conda-forge 运行时里 Python 的 OpenSSL 默认 CA 路径是构造机占位符（`/Users/runner/miniforge3/conda-bld/.../ssl/cert.pem`），又没有 `certifi`。`engines.ytdlp_env()` 现在会注入 `SSL_CERT_FILE=<运行时>/ssl/cacert.pem`（并设 `REQUESTS_CA_BUNDLE`/`CURL_CA_BUNDLE`）；独立终端跑 `runtime/bin/yt-dlp` 也已在启动器里补上。可用 `SSL_CERT_FILE` 或 `LAFENG_NODE` 覆盖。
- **YouTube 缺高码率 / 日志 `No supported JavaScript runtime` / `n challenge solving failed`**：yt-dlp 默认只启用 deno；`engines.find_js_runtime()` 找到 node（PATH、`/opt/homebrew/bin/node` 等）就自动加 `--js-runtimes node`，并把它所在目录放进子进程 PATH。另注意：宿主（WorkBuddy）注入的 `NODE_OPTIONS` shim 与 `ELECTRON_RUN_AS_NODE` 会阻断 node 读取 yt-dlp 的 EJS 脚本，`ytdlp_env()` 已主动剔除这类宿主环境变量。
- **HF 的 `/blob/main/xxx.gguf` 下载成网页**：`/blob/` 是网页版文件页不是文件本体，已改判为 `hf download --include xxx.gguf`（meta 带 revision/include）；想要 aria2 多线程分段请把 `/blob/` 手动换成 `/resolve/`（仍走 `direct`）。`/tree/<rev>/<dir>` 整目录、仓库首页仍走 `hf download`。

## 已知边界（如实说）

- **16 连接上限**：aria2 对单个服务器的连接数上限就是 16，`connections` 不能更大；想再快只能换镜像/分段还差不多的协议。宣传「64 线程」的壳，单服务器实测也绕不开这条。
- **重试的代价**：直链取消后重试会借 `.aria2` 控制文件续传；视频任务取消后重试从头来（yt-dlp 的分片文件保留但进度重算）。
- **不能暂停视频任务**：yt-dlp 没有优雅暂停，只能取消；面板只给直链任务显示暂停。
- **hf 进度较粗**：靠解析 tqdm 百分比，没有速度/ETA；目录本身是最终产物（`file_path` 指向目录）。
- **不做 DRM / 登录墙绕过**：yt-dlp 对需要登录或带 DRM 的站点不保证可用；不提供任何破解、去 DRM 能力。
- **不做浏览器嗅探扩展**：要「页面上悬浮下载按钮」，可另装 yt-dlp 系扩展或换成带扩展的开源下载器（Gopeed / Motrix），任务文件仍在 `save_dir` 里。
- **B 站高码率**可能需要 cookies：yt-dlp 支持 `--cookies-from-browser`，本仓库暂时没接进面板；需要时可在 `engines.py` 的 `_ytdlp_base` 里加参数，或直接用 `yt-dlp --cookies-from-browser chrome <url>`。

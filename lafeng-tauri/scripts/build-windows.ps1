# 拉风 · Windows 打包脚本（在 Windows 10/11 x64 上以 PowerShell 运行）
# 用法： powershell -ExecutionPolicy Bypass -File scripts\build-windows.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

Write-Host "== 拉风 Windows 打包 ==" -ForegroundColor Cyan

# 1) 环境检查
$missing = @()
foreach ($tool in @("node", "npm", "cargo", "rustc")) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { $missing += $tool }
}
if ($missing.Count -gt 0) {
    Write-Host ("缺少构建工具: " + ($missing -join ", ")) -ForegroundColor Red
    Write-Host "请先安装: Node.js LTS (https://nodejs.org) 与 Rust (https://rustup.rs，需勾选 MSVC 工具链及 VS Build Tools C++)"
    exit 1
}
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "提示: PATH 中没有 python —— 应用运行时需要 Python 3.10+ 来启动 dlkit 后端（安装时勾选 Add python.exe to PATH）" -ForegroundColor Yellow
}
foreach ($engine in @("aria2c", "yt-dlp", "ffmpeg", "hf")) {
    if (-not (Get-Command $engine -ErrorAction SilentlyContinue)) {
        Write-Host "提示: PATH 中未找到 $engine —— 安装包能构建，但对应下载类型运行时需要它（见 docs\WINDOWS.md）" -ForegroundColor Yellow
    }
}

# 2) 依赖与打包
if (-not (Test-Path "node_modules") -or -not (Test-Path "node_modules\@tauri-apps\cli")) {
    npm install --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { Write-Host "npm install 失败；可尝试换 npm 镜像: npm config set registry https://registry.npmmirror.com" -ForegroundColor Red; exit 1 }
}

npx tauri build --bundles nsis
if ($LASTEXITCODE -ne 0) { Write-Host "tauri build 失败，请查看上面的错误输出" -ForegroundColor Red; exit 1 }

$outDir = Join-Path $root "src-tauri\target\release\bundle\nsis"
$exe = Get-ChildItem $outDir -Filter "*-setup.exe" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($exe) {
    Write-Host ""
    Write-Host ("完成 ✓ 安装包: " + $exe.FullName + "  (" + [math]::Round($exe.Length / 1MB, 1) + " MB)") -ForegroundColor Green
    Write-Host "建议装完立刻验证: 启动 拉风 → 设置/引擎体检 → 粘贴一个直链看队列是否开始下载"
} else {
    Write-Host "未在 $outDir 找到安装包，请检查 tauri build 输出" -ForegroundColor Red
    exit 1
}

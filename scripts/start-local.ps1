$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$BackendDir = Join-Path $RootDir "backend"
$FrontendDir = Join-Path $RootDir "frontend"
$VenvDir = Join-Path $BackendDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvServer = Join-Path $VenvDir "Scripts\cowrite-server.exe"

if (-not $env:HOST) { $env:HOST = "127.0.0.1" }
if (-not $env:PORT) { $env:PORT = "8092" }
if (-not $env:COWRITE_AUTH_MODE) { $env:COWRITE_AUTH_MODE = "local" }
if (-not $env:DATA_DIR) { $env:DATA_DIR = Join-Path $HOME ".cowrite" }
if (-not $env:BASE_PATH) { $env:BASE_PATH = "" }

New-Item -ItemType Directory -Force -Path $env:DATA_DIR | Out-Null

if (-not (Test-Path $VenvPython)) {
  Write-Host "[CoWrite] 创建独立 Python 虚拟环境：$VenvDir"
  if (Get-Command uv -ErrorAction SilentlyContinue) {
    & uv venv $VenvDir
  } else {
    & python -m venv $VenvDir
  }
}

if (-not (Test-Path $VenvServer)) {
  Write-Host "[CoWrite] 安装后端依赖..."
  if (Get-Command uv -ErrorAction SilentlyContinue) {
    & uv pip install --python $VenvPython -e $BackendDir
  } else {
    & $VenvPython -m pip install -e $BackendDir
  }
}

$IndexHtml = Join-Path $FrontendDir "dist\index.html"
if (-not (Test-Path $IndexHtml)) {
  Write-Host "[CoWrite] 检测到未构建前端，正在执行构建..."
  if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    throw "未检测到 npm，请先安装 Node.js 20+ 后重试。"
  }
  Push-Location $FrontendDir
  try {
    if (-not (Test-Path "node_modules")) {
      & npm install --no-audit --no-fund
    }
    & npm run build
  } finally {
    Pop-Location
  }
}

if (-not $env:FRONTEND_DIST_DIR) { $env:FRONTEND_DIST_DIR = Join-Path $FrontendDir "dist" }
if (-not $env:COWRITE_MIGRATIONS_DIR) { $env:COWRITE_MIGRATIONS_DIR = Join-Path $BackendDir "migrations" }

Write-Host "[CoWrite] 正在启动双写 CoWrite（Ctrl+C 停止）"
& $VenvServer

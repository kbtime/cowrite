param(
  [switch]$Rebuild,
  [Parameter(ValueFromRemainingArguments = $true)]
  [string[]]$ExtraArgs
)

$ErrorActionPreference = "Stop"

foreach ($Arg in $ExtraArgs) {
  if ($Arg -eq "--rebuild") {
    $Rebuild = $true
  } elseif ($Arg -eq "-h" -or $Arg -eq "--help") {
    Write-Host "用法: .\scripts\start-local.ps1 [-Rebuild | --rebuild]"
    exit 0
  } else {
    throw "未知参数: $Arg（支持 -Rebuild / --rebuild / --help）"
  }
}

function Invoke-Checked {
  param(
    [Parameter(Mandatory = $true)][string]$Label,
    [Parameter(Mandatory = $true)][scriptblock]$Command
  )
  & $Command
  if ($LASTEXITCODE -ne 0) {
    throw "$Label 失败（退出码 $LASTEXITCODE）。"
  }
}

function Test-FrontendNeedsBuild {
  param(
    [string]$FrontendDir,
    [string]$IndexHtml,
    [bool]$Force
  )
  if ($Force -or -not (Test-Path $IndexHtml)) {
    return $true
  }
  $DistTime = (Get-Item $IndexHtml).LastWriteTimeUtc
  $WatchFiles = @(
    "package.json",
    "package-lock.json",
    "index.html",
    "vite.config.ts",
    "tsconfig.json",
    "tailwind.config.cjs",
    "postcss.config.cjs"
  )
  foreach ($Name in $WatchFiles) {
    $Path = Join-Path $FrontendDir $Name
    if ((Test-Path $Path) -and ((Get-Item $Path).LastWriteTimeUtc -gt $DistTime)) {
      return $true
    }
  }
  $SrcDir = Join-Path $FrontendDir "src"
  if (Test-Path $SrcDir) {
    $Newer = Get-ChildItem -Path $SrcDir -Recurse -File |
      Where-Object { -not $_.Name.StartsWith("._") -and $_.LastWriteTimeUtc -gt $DistTime } |
      Select-Object -First 1
    if ($null -ne $Newer) {
      return $true
    }
  }
  return $false
}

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
    Invoke-Checked "uv venv" { & uv venv $VenvDir }
  } else {
    Invoke-Checked "python -m venv" { & python -m venv $VenvDir }
  }
}

if (-not (Test-Path $VenvServer)) {
  Write-Host "[CoWrite] 安装后端依赖..."
  if (Get-Command uv -ErrorAction SilentlyContinue) {
    Invoke-Checked "uv pip install" { & uv pip install --python $VenvPython -e $BackendDir }
  } else {
    Invoke-Checked "pip install" { & $VenvPython -m pip install -e $BackendDir }
  }
}

$IndexHtml = Join-Path $FrontendDir "dist\index.html"
if (Test-FrontendNeedsBuild -FrontendDir $FrontendDir -IndexHtml $IndexHtml -Force:$Rebuild.IsPresent) {
  Write-Host "[CoWrite] 正在构建前端资源..."
  if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    throw "未检测到 npm，请先安装 Node.js 20+ 后重试。"
  }
  Push-Location $FrontendDir
  try {
    $LockFile = Join-Path $FrontendDir "package-lock.json"
    $InstalledLock = Join-Path $FrontendDir "node_modules\.package-lock.json"
    $NeedInstall = (-not (Test-Path "node_modules")) -or
      ((Test-Path $LockFile) -and (-not (Test-Path $InstalledLock))) -or
      ((Test-Path $LockFile) -and ((Get-Item $LockFile).LastWriteTimeUtc -gt (Get-Item $InstalledLock).LastWriteTimeUtc))
    if ($NeedInstall) {
      Invoke-Checked "npm install" { & npm install --no-audit --no-fund }
    }
    Invoke-Checked "npm run build" { & npm run build }
  } finally {
    Pop-Location
  }
  if (-not (Test-Path $IndexHtml)) {
    throw "前端构建完成但未找到 $IndexHtml。"
  }
}

if (-not $env:FRONTEND_DIST_DIR) { $env:FRONTEND_DIST_DIR = Join-Path $FrontendDir "dist" }
if (-not $env:COWRITE_MIGRATIONS_DIR) { $env:COWRITE_MIGRATIONS_DIR = Join-Path $BackendDir "migrations" }

Write-Host "[CoWrite] 正在启动双写 CoWrite（Ctrl+C 停止）"
& $VenvServer
exit $LASTEXITCODE

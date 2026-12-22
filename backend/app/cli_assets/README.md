# 双写（CoWrite）CLI 安装与使用手册

`cowrite.py` 是双写（CoWrite）的零依赖单文件命令行工具，仅使用 Python 3.9+ 标准库，支持 macOS / Linux / Windows。

## 环境变量与凭据优先级

1. `--base-url` → 环境变量 `COWRITE_BASE_URL` → 默认 `http://127.0.0.1:8092`（子路径部署请带上前缀，如 `https://your-host/cowrite`）。
2. Token 查找顺序（绝不回显明文）：
   - `COWRITE_TOKEN`
   - `--token-file` 或 `COWRITE_TOKEN_FILE`
   - `~/.config/cowrite/token`（建议 `chmod 600`）
   - 若以上均未配置且服务地址为本机回环（`127.0.0.1` / `localhost` / `::1`），CLI 将免 Token 直连本机模式服务；远程服务或密码模式必须提供 Token。

## macOS / Linux 安装（密码模式 / 远程服务）

请先在网页「设置 → Agent 接入与凭据」签发 `cw_` Token（需要 `docs:read`，推稿与提案另需 `docs:write`），并保存到 `~/.config/cowrite/token`：

```bash
export COWRITE_BASE_URL="https://your-host"   # 子路径部署请改为 https://your-host/cowrite
mkdir -p "$HOME/.config/cowrite" "$HOME/.local/bin"
chmod 700 "$HOME/.config/cowrite"
chmod 600 "$HOME/.config/cowrite/token"

TOKEN="$(cat "$HOME/.config/cowrite/token")"
curl -fsSL -H "Authorization: Bearer $TOKEN" "$COWRITE_BASE_URL/api/cli/cowrite.py" -o "$HOME/.local/bin/cowrite"
curl -fsSL -H "Authorization: Bearer $TOKEN" "$COWRITE_BASE_URL/api/cli/SKILL.md" -o "$HOME/.config/cowrite/SKILL.md"
unset TOKEN
chmod +x "$HOME/.local/bin/cowrite"

cowrite --base-url "$COWRITE_BASE_URL" check
```

## Windows（PowerShell）安装

```powershell
$baseUrl = "https://your-host"  # 子路径部署请改为 https://your-host/cowrite
$cfgDir = Join-Path $env:USERPROFILE ".config\cowrite"
$binDir = Join-Path $env:USERPROFILE ".local\bin"
$tokenFile = Join-Path $cfgDir "token"
New-Item -ItemType Directory -Force -Path $cfgDir, $binDir | Out-Null
$token = (Get-Content -Raw -Path $tokenFile).Trim()
$headers = @{ Authorization = "Bearer $token" }
$cliFile = Join-Path $cfgDir "cowrite.py"
Invoke-WebRequest -UseBasicParsing -Headers $headers -Uri "$baseUrl/api/cli/cowrite.py" -OutFile $cliFile
Invoke-WebRequest -UseBasicParsing -Headers $headers -Uri "$baseUrl/api/cli/SKILL.md" -OutFile (Join-Path $cfgDir "SKILL.md")
Remove-Variable token, headers -ErrorAction SilentlyContinue
[System.IO.File]::WriteAllText((Join-Path $binDir "cowrite.cmd"), "@echo off`r`npython `"$cliFile`" %*`r`n", [System.Text.UTF8Encoding]::new($false))
& (Join-Path $binDir "cowrite.cmd") --base-url $baseUrl check
```

## 本机模式直用（免 Token）

本机通过 `scripts/start-local.sh` 或 `cowrite-server` 启动后，可直接运行：

```bash
python3 cli/cowrite.py check
```

## 全部 7 条常用命令

`<url-or-id>` 可传文档 ID（`doc_123456`）、当前链接（`https://example.com/coauthor/doc/doc_123456`）或旧链接（`https://example.com/coauthor/doc_123456`）。链接只提供文档 ID，服务地址仍由 `--base-url` 或 `COWRITE_BASE_URL` 指定。

```bash
cowrite check
cowrite list --q '关键词' --status pending_review --tag '方案'
cowrite push --title '初稿标题' --file draft.md --folder '已有大类' --tag '标签1,标签2'
cowrite read <url-or-id> [--save-md local.md] [--no-body] [--json]
cowrite propose <url-or-id> --mark 1 --text '修订建议' --note '原因'
cowrite propose <url-or-id> --quote '原文' --context-before '前文' --text '修订建议' --note '原因'
cowrite propose <url-or-id> --ann <ann_id> --file patch.md --note '原因'
cowrite propose <url-or-id> --full --file revised.md --note '全文修订'
cowrite meta <url-or-id> --folder '已有大类' --tag '标签1,标签2'
cowrite pull <url-or-id> [--final] [-o out.md] [--force] [--keep-marks] [--stdout]
```

> 说明：`cowrite read` 会自动展示 8 类审阅标记的自定义修订指令（`--json` 原样透出 `mark_semantics` 与每条 `semantic_marks[].label`/`instruction`）及 `latest_final_version`。`cowrite pull` 默认取当前工作稿，显式传入 `--final` 时仅拉取最近一次定稿版本（无定稿返回 `404 final_not_found` 且不回退为工作稿），并默认拒绝覆盖本地已存在的同名文件；如需替换已有文件，请显式传入 `--force`，或使用 `-o` 指定新路径。

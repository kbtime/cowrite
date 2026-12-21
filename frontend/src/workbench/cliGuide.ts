/** Helpers for rendering CoWrite CLI (cowrite.py) install scripts and 4-line SSOT Agent prompt. */

const TOKEN_PLACEHOLDER = '<替换为你的文档 Token>'

export function sanitizeSingleLine(value: string): string {
  return value.replace(/[\u0000-\u001f\u007f]/g, '')
}

function normalizedBase(baseUrl: string): string {
  return sanitizeSingleLine(baseUrl).replace(/\/+$/, '')
}

export function shellSingleQuote(value: string): string {
  return `'${sanitizeSingleLine(value).replace(/'/g, "'\\''")}'`
}

export function psSingleQuote(value: string): string {
  return `'${sanitizeSingleLine(value).replace(/'/g, "''")}'`
}

export function cowriteApiEndpoint(baseUrl: string): string {
  return `${normalizedBase(baseUrl)}/api`
}

export function cowriteCliDownloadUrls(baseUrl: string) {
  const base = normalizedBase(baseUrl)
  return {
    readme: `${base}/api/cli/README.md`,
    script: `${base}/api/cli/cowrite.py`,
    skill: `${base}/api/cli/SKILL.md`,
  }
}

function posixTokenWriteLines(tokenLiteral: string): string[] {
  return [
    'mkdir -p "$HOME/.config/cowrite" "$HOME/.local/bin"',
    'chmod 700 "$HOME/.config/cowrite"',
    'TOKEN_FILE="$HOME/.config/cowrite/token"',
    `(umask 077 && printf '%s\\n' ${shellSingleQuote(tokenLiteral)} > "$TOKEN_FILE")`,
    'chmod 600 "$TOKEN_FILE"',
  ]
}

export function posixRemoteInstallScript(baseUrl: string, tokenLiteral = TOKEN_PLACEHOLDER): string {
  const base = normalizedBase(baseUrl)
  const urls = cowriteCliDownloadUrls(base)
  return [
    ...posixTokenWriteLines(tokenLiteral),
    'TOKEN="$(cat "$TOKEN_FILE")"',
    `curl -fsSL -H "Authorization: Bearer $TOKEN" ${shellSingleQuote(urls.readme)} -o "$HOME/.config/cowrite/README.md"`,
    `curl -fsSL -H "Authorization: Bearer $TOKEN" ${shellSingleQuote(urls.script)} -o "$HOME/.local/bin/cowrite"`,
    `curl -fsSL -H "Authorization: Bearer $TOKEN" ${shellSingleQuote(urls.skill)} -o "$HOME/.config/cowrite/SKILL.md"`,
    'unset TOKEN',
    'chmod +x "$HOME/.local/bin/cowrite"',
    `"$HOME/.local/bin/cowrite" --base-url ${shellSingleQuote(base)} check`,
  ].join('\n')
}

function windowsTokenWriteLines(tokenLiteral: string): string[] {
  return [
    '$cfgDir = Join-Path $env:USERPROFILE ".config\\cowrite"',
    '$binDir = Join-Path $env:USERPROFILE ".local\\bin"',
    '$tokenFile = Join-Path $cfgDir "token"',
    '$cmdFile = Join-Path $binDir "cowrite.cmd"',
    'New-Item -ItemType Directory -Force -Path $cfgDir, $binDir | Out-Null',
    `[System.IO.File]::WriteAllText($tokenFile, ${psSingleQuote(tokenLiteral)} + "\`n", [System.Text.UTF8Encoding]::new($false))`,
    'icacls $tokenFile /inheritance:r /grant:r "${env:USERNAME}:(R,W)" | Out-Null',
  ]
}

export function windowsRemoteInstallScript(baseUrl: string, tokenLiteral = TOKEN_PLACEHOLDER): string {
  const base = normalizedBase(baseUrl)
  const urls = cowriteCliDownloadUrls(base)
  return [
    ...windowsTokenWriteLines(tokenLiteral),
    '$readmeFile = Join-Path $cfgDir "README.md"',
    '$cliFile = Join-Path $cfgDir "cowrite.py"',
    '$skillFile = Join-Path $cfgDir "SKILL.md"',
    '$token = (Get-Content -Raw -Path $tokenFile).Trim()',
    '$headers = @{ Authorization = "Bearer $token" }',
    `Invoke-WebRequest -UseBasicParsing -Headers $headers -Uri ${psSingleQuote(urls.readme)} -OutFile $readmeFile`,
    `Invoke-WebRequest -UseBasicParsing -Headers $headers -Uri ${psSingleQuote(urls.script)} -OutFile $cliFile`,
    `Invoke-WebRequest -UseBasicParsing -Headers $headers -Uri ${psSingleQuote(urls.skill)} -OutFile $skillFile`,
    'Remove-Variable token, headers -ErrorAction SilentlyContinue',
    '[System.IO.File]::WriteAllText($cmdFile, "@echo off`r`npython `"$cliFile`" %*`r`n", [System.Text.UTF8Encoding]::new($false))',
    `& $cmdFile --base-url ${psSingleQuote(base)} check`,
  ].join('\n')
}

export function agentAccessPrompt(baseUrl: string): string {
  const urls = cowriteCliDownloadUrls(baseUrl)
  return [
    '请接入 双写（CoWrite）文档 CLI（cowrite）：',
    `1. 使用本机 Token（或我刚给你的 Token，立即存为 0600 文件，严禁回显或写入日志/代码仓），在请求头带 Authorization: Bearer <TOKEN> 拉取安装手册：${urls.readme}`,
    '2. 严格按 README.md 指引自行下载并安装 cowrite.py 与 SKILL.md。',
    '3. 完成后执行 `cowrite check` 验通并回报就绪。',
  ].join('\n')
}

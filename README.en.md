# CoWrite (双写)

[简体中文](README.md) | English

A lightweight, open-source human-AI Markdown review and revision workbench — annotate with semantic marks, accept or skip red-green diffs hunk by hunk, and export clean Markdown anywhere.

![CoWrite Workbench with Hunk-by-Hunk Red-Green Diff](docs/assets/workbench-diff.png)

## Key Features

- **8 Semantic Review Marks**: Red, yellow highlight, green highlight, bold, italic, underline, wavy underline, and strikethrough carry exact review intent to LLMs or external agents, and are cleanly stripped on copy, download, or `cowrite pull` by default.
- **Final versions** — Confirm a draft to keep a read-only version in document history. Resume editing at any time without overwriting that version. Finalizing does not download a file.
- **Sync and export** — Content and collaboration state sync independently. Open More to copy a link or clean Markdown, download the current draft, or refresh sync. Use `cowrite pull` for the current draft or add `--final` for the latest finalized version.
- **Hunk-by-Hunk Diff & One-Step Undo**: Fold unchanged context paragraphs, check/accept/skip individual hunks, undo any accepted step via snapshot restore, and compare full version history.
- **Zero External Middleware & Secure Dual Auth**: Built on FastAPI + SQLite WAL + Vue 3 + TipTap with no Postgres, Redis, or object store required. Ships with `local` (loopback-only fail-closed mode) and `password` (`scrypt`, Fernet-encrypted LLM keys, SHA-256 `cw_` tokens, non-root UID `10001`, optional OIDC SSO disabled by default).

## End-to-End Demo

![CoWrite Human-AI Co-Authoring Workflow Demo](docs/assets/demo.gif)

`Document List → Selection Marks & Annotations → Hunk-by-Hunk Diff Accept → One-Step Undo → Clean .md Export`

## Dual Quick-Start Tracks

### Option 1: Local, No Docker (1 Minute)

Data is stored locally in `~/.cowrite`:

```bash
# macOS / Linux (pass --rebuild to force a frontend rebuild)
./scripts/start-local.sh
```

```powershell
# Windows (PowerShell; pass -Rebuild to force a frontend rebuild)
.\scripts\start-local.ps1
```

Open `http://127.0.0.1:8092` — passwordless loopback access works out of the box, and the local CLI connects without a token.

> Security boundary: `COWRITE_AUTH_MODE=local` enforces a fail-closed loopback guard (`127.0.0.1` / `localhost` / `::1`) and refuses to start on any non-loopback bind address.

### Option 2: Docker Compose Self-Hosting

```bash
cp .env.example .env
docker compose up -d
```

Open `http://127.0.0.1:8092` to create the admin account.

- **Data Volume & Non-Root Ownership**: Defaults to the named volume `cowrite_data:/data`, inheriting `10001:10001` ownership automatically on first start. If switching to a host bind-mount (`./data:/data`), run `mkdir -p data && chown 10001:10001 data` first.
- **Upgrading from v1.0.0 / v1.0.1**: Legacy `./data:/data` bind mounts are not mounted automatically after upgrading. Keep a backup of `./data` for rollback and choose one option:
  1. Keep `- ./data:/data` in `docker-compose.yml` (with `chown -R 10001:10001 ./data`);
  2. Or stop the container (`docker compose down`), back up `./data`, copy BOTH `cowrite.db` (plus `-wal`/`-shm` if present) AND `.secret_key` (`0600`, owner `10001:10001`) into the `cowrite_data` volume, start the service, and verify login, documents, and LLM settings before removing backups.
- **Headless Admin Setup**: Set `COWRITE_ADMIN_USER` and `COWRITE_ADMIN_PASSWORD` in `.env` (takes effect only in `password` mode when no user exists yet).
- **Single-Image Subpath Hosting**: Set `BASE_PATH=/cowrite` to mount under a subpath without rebuilding the frontend.
- **Optional OIDC SSO**: Available in `password` mode only, disabled by default; an empty allowlist (`OIDC_ALLOWED_SUBS` / `OIDC_ALLOWED_EMAILS`) fails closed.

## 30-Second AI Agent Integration

Issue a `cw_` token (`docs:read` / `docs:write`) under **Settings → Agent Access & Credentials**, store it in a `0600` file on the agent host, and send this 4-line bootstrap prompt (no plaintext token):

```text
请接入 双写（CoWrite）文档 CLI（cowrite）：
1. 使用本机 Token（或我刚给你的 Token，立即存为 0600 文件，严禁回显或写入日志/代码仓），在请求头带 Authorization: Bearer <TOKEN> 拉取安装手册：https://your-host/api/cli/README.md
2. 严格按 README.md 指引自行下载并安装 cowrite.py 与 SKILL.md。
3. 完成后执行 `cowrite check` 验通并回报就绪。
```

### Zero-Dependency CLI (All 7 Commands)

Single-file Python 3.9+ `cli/cowrite.py` using only the standard library:

```bash
cowrite check
cowrite list [--q 'keyword'] [--status pending_review|revising|finalized] [--tag 'tag']
cowrite push --title 'Title' --file draft.md [--folder 'Existing'] [--tag 'a,b']
cowrite read <url-or-id> [--save-md local.md] [--no-body] [--json]
cowrite propose <url-or-id> --mark 1 --text 'suggestion' --note 'reason'
cowrite propose <url-or-id> --quote 'original' --context-before 'before' --text 'suggestion' --note 'reason'
cowrite propose <url-or-id> --ann <ann_id> --file patch.md --note 'reason'
cowrite propose <url-or-id> --full --file revised.md --note 'full revision'
cowrite meta <url-or-id> [--folder 'Existing' | --unfiled] [--tag 'a,b' | --clear-tags]
cowrite pull <url-or-id> [--final] [-o out.md] [--force] [--keep-marks] [--stdout]
```

## Interface Screenshots

### Document List: 2-Level Folders, Collapsible Tags & 3-State Flow

![Document List with Folders and Tags Rail](docs/assets/doc-list.png)

### Selection Marks & Inline Annotation Bar

![Selection Marks and Annotation Toolbar](docs/assets/selection-annotate.png)

### Settings: Agent Tokens & 4-Line Bootstrap Prompt

![Settings and Agent Bootstrap Guide](docs/assets/settings-agent.png)

## Key Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `HOST` | `127.0.0.1` (Docker `0.0.0.0`) | Bind address. |
| `PORT` | `8092` | Listening port. |
| `COWRITE_AUTH_MODE` | `local` (Docker `password`) | `local` loopback-only; `password` login + tokens. |
| `DATA_DIR` | `~/.cowrite` (Docker `/data`) | Runtime data directory (`cowrite.db`, `.secret_key`). |
| `APP_SECRET_KEY` | Auto-generated | Fernet master key for LLM API keys; saved to `.secret_key` (`0600`) if unset. |
| `BASE_PATH` | `""` | Optional subpath prefix (e.g. `/cowrite`). |
| `PUBLIC_BASE_URL` | Empty | Public URL used for CLI install & share links; defaults to browser origin. |
| `COWRITE_ADMIN_USER` / `COWRITE_ADMIN_PASSWORD` | Empty | Optional headless admin bootstrap in `password` mode (empty DB only). |
| `COOKIE_SECURE` | `false` | Set `true` behind HTTPS. |
| `LLM_BASE_URL` / `LLM_API_KEY` | Empty | Optional default OpenAI-compatible API endpoint and key. |
| `LLM_FAST_MODEL` / `LLM_STRONG_MODEL` | `gpt-4o-mini` / `gpt-4o` | Default fast / strong models. |
| `OIDC_ENABLED` | `false` | Optional OIDC SSO (`password` mode only, fail-closed allowlist). |

## Development & Links

```bash
# Backend tests & lint
cd backend && .venv/bin/pytest -v
uvx ruff check backend && uvx ruff format --check backend

# Frontend tests & build
cd frontend && npm ci && npm test && npm run build

# CLI unit tests (Python 3.9+ stdlib)
python3 -m unittest discover -s cli -p 'test_*.py' -v
```

- [PRD](docs/PRD.md) · [Architecture](docs/ARCHITECTURE.md) · [Test Plan](docs/TEST_PLAN.md)
- [Contributing Guide](CONTRIBUTING.md) · [Security Policy](SECURITY.md)

## License & Attribution

**Independently developed by lhong (廖宏) · WeChat Official Account: 宏大大的AI幻觉 · [Apache-2.0](LICENSE)**

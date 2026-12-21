# 参与贡献指南（CONTRIBUTING）

感谢你关注并参与「双写（CoWrite）」开源项目！

## 1. 目录结构

- `backend/`：FastAPI + SQLite WAL 后端、认证与加密配置、文档双写引擎、`app/cli_assets/`。
- `frontend/`：Vue 3 + TypeScript + Vite + TipTap + Tailwind（`preflight: false`），工作台模块位于 `frontend/src/workbench/`。
- `cli/`：Python 3.9+ 纯标准库零依赖命令行工具（`cowrite.py`、`SKILL.md`、`README.md`、`test_cowrite.py`）。
- `scripts/`：本机无 Docker 启动脚本（`start-local.sh` / `start-local.ps1`）。
- `docs/`：产品需求、系统架构、测试方案与实景演示资源。

## 2. 提交前本地检查

请在仓库根目录运行并通过以下全部检查：

```bash
# 后端测试与代码检查
cd backend && .venv/bin/pytest -v
uvx ruff check backend && uvx ruff format --check backend

# 前端测试与生产构建
cd frontend && npm ci && npm test && npm run build

# CLI 单元测试（Python 3.9+ 纯标准库）
python3 -m unittest discover -s cli -p 'test_*.py' -v
```

## 3. 核心工程约定

1. **CLI 资产逐字节一致**：修改 `cli/cowrite.py`、`cli/SKILL.md` 或 `cli/README.md` 时，必须同步更新 `backend/app/cli_assets/` 下同名文件，确保 SHA-256 完全一致（CI 会自动校验）。
2. **UI 规范**：保持纸墨色系与国内可达系统中文无衬线字体栈；不要引入外部字体 CDN；不要使用 Emoji 充当图标（统一使用 `AppIcon.vue` 线性 SVG）；确保移动端与桌面端零横向溢出。
3. **安全与隐私**：切勿在代码、测试、截图或 PR 中提交真实 API Key、Token、私有域名、内网 IP 或数据库文件。`COWRITE_AUTH_MODE=local` 必须维持回环 Fail-Closed 护栏。
4. **文档与协议**：所有贡献默认遵循本仓 [Apache License 2.0](LICENSE) 协议。

## 4. Pull Request 流程

1. Fork 本仓并从 `main` 拉出特性分支。
2. 保持改动聚焦，为新增行为补充对应单测。
3. 确认 GitHub Actions 全部检查通过（`Backend`、`Frontend`、`CLI`、`Hygiene`）。
4. 在 PR 描述中简要说明改动动机、验证方式以及界面变更截图（如涉及前端 UI）。

---

*English summary: Fork `main`, keep PRs focused with tests, run backend `pytest` + `ruff`, frontend `npm test && npm run build`, and `cli` stdlib `unittest`. Keep `cli/` and `backend/app/cli_assets/` byte-identical, never commit secrets or external font CDNs, and submit under Apache-2.0.*

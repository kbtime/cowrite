# CoWrite（双写）项目开发宪法（AGENTS.md）

本项目是「双写（CoWrite）」独立开源仓（Apache-2.0）：面向人机协同审阅与修订 Markdown 文档的轻量级工作台（FastAPI + SQLite WAL + Vue 3 + TipTap + 零依赖 Python CLI）。

## 1. 目录与架构边界

- `backend/`：FastAPI 后端（SQLite WAL 零外部中间件）、`local`/`password` 双认证模式、可选 OIDC SSO（默认关闭）、Fernet 加密 LLM 配置、Token 管理、文档双写引擎、运行时子路径 `BASE_PATH` 托管、`app/cli_assets/`、`app/cli_server.py`。
- `frontend/`：Vue 3 + TypeScript + Vite 7 + TipTap 3 + Tailwind 3（`preflight: false`），工作台模块统一在 `frontend/src/workbench/`（样式 `cowrite.css`）。
- `cli/`：Python 3.9+ 纯标准库零依赖 CLI（`cowrite.py`、`SKILL.md`、`README.md`、`test_cowrite.py`），共 7 条命令：`check`/`list`/`push`/`read`/`propose`/`meta`/`pull`。**必须与 `backend/app/cli_assets/{cowrite.py,SKILL.md,README.md}` 逐字节一致**（有单测守卫）。
- `scripts/`：本机无 Docker 一键启动脚本（`start-local.sh` / `start-local.ps1`）。
- `docs/`：`PRD.md`、`ARCHITECTURE.md`、`TEST_PLAN.md`。
- 唯一运行数据目录：`${DATA_DIR}`（Docker 默认 `/data`，本机默认 `~/.cowrite`），包含 `cowrite.db` 与 `.secret_key`（`0600`）。

## 2. 核心 API 路由契约

- 健康检查：`GET /api/healthz`（根路径始终 200；子路径下 `{BASE_PATH}/api/healthz` 同样 200）。
- 认证：`GET /api/auth/session`、`POST /api/auth/{setup,login,logout}`、可选 `GET /api/auth/oidc/{login,callback}`（`local` 模式下关闭 OIDC，`setup`/`login` 返 `409 local_mode_active`）。
- 管理员设置与凭据（仅网页端，拒绝 Bearer Token）：`GET/PUT /api/settings/llm`、`POST /api/settings/llm/test`、`GET/POST /api/tokens`、`PATCH/DELETE /api/tokens/{id}`。
- 文档双写（双鉴权；`local` 模式下回环免 Token）：`/api/sync`、`/api/folders`（增删改仅限管理员网页端）、`/api/docs`、`/api/docs/{id}/sync`、`/api/docs/{id}/download?strip_marks=1|0`、`/api/docs/{id}/meta`、`/api/docs/{id}/proposals`、`/api/cli/{cowrite.py,SKILL.md,README.md}`。
- 文档生命周期固定 3 态：`pending_review`（待审阅）→ `revising`（修订中）→ `finalized`（已定稿）。
- 修订记录由管理员网页端按文档游标读取。正文与修订事件同事务写入，来源、提交者、模型声明与采纳者分别记录，旧归属缺证据时显示「未记录」。

## 3. 唯一标准测试、构建与检查命令

在仓库根目录执行：

```bash
# 后端测试与代码检查
cd backend && .venv/bin/pytest -v
uvx ruff check backend
uvx ruff format --check backend

# 前端测试与构建
cd frontend && npm test && npm run build

# CLI 单元测试（Python 3.9+ 纯标准库）
python3 -m unittest discover -s cli -p 'test_*.py' -v

# 全仓脱敏扫描（提交前必跑，须 0 命中；模式串请勿硬编码在仓内）
grep -rnEi "${COWRITE_DENY_PATTERN:?set deny pattern}" . \
  --exclude-dir=.git --exclude-dir=.venv --exclude-dir=node_modules --exclude-dir=dist --exclude='._*'
```

## 4. 单镜像运行时 `BASE_PATH` 规则

- 前端构建使用占位符 `base: '/__COWRITE_BASE__/'`（`vite.config.ts`），所有路由视图静态导入，避免动态 chunk 相对路径错位。
- 后端运行时按 `BASE_PATH`（默认空 `""`，或 `/cowrite` 等单/多段路径）挂载 API、`/assets`，并在返回 `index.html` 时替换 `/__COWRITE_BASE__/` 且注入 `window.__COWRITE_CONFIG__`。
- 前端所有请求一律经 `runtimeConfig.ts` 的 `apiUrl()`，路由跳转使用 Vue Router base，路由统一为 `/`、`/doc/:docId`、`/settings`、`/login`、`/setup`。

## 5. 已知工程暗坑

- **FastAPI `Literal[int]` 查询参数**：在 `from __future__ import annotations` 下直接声明 `page_size: Literal[10, 20, 50] = Query(...)` 会导致字符串查询参数校验报 422；须改为 `int = Query(...)` 并在函数内校验集合。
- **macOS 外置盘 `._*` AppleDouble 与 `uv pip install ruff`**：部分 wheel 解压时会在外置盘生成 `._ruff` 导致 RECORD 校验失败；本地代码检查统一使用 `uvx ruff`。
- **TipTap 语义标记色值**：文档核心 `document.py` 使用 `#ffe0db`（红）、`#ffef9f`（黄）、`#ccf1dd`（绿），前后端必须保持一致。

## 6. 安全红线

- **本机模式 Fail-Closed 护栏**：`COWRITE_AUTH_MODE=local` 仅允许绑定回环地址（`127.0.0.1` / `localhost` / `::1`）；设为非回环地址时必须直接报错拒绝启动。
- 管理员密码使用 stdlib `hashlib.scrypt` 加盐哈希 + 恒时校验；首次初始化仅允许空库执行，已初始化返 `409`。
- Agent Token 前缀 `cw_`，`secrets.token_urlsafe(32)` 生成，数据库仅存 SHA-256 hex；Scope 仅支持 `docs:read` 与 `docs:write`。
- LLM `api_key` 经 `APP_SECRET_KEY`（未配时自动生成 32 字节密钥存 `DATA_DIR/.secret_key` `0600`）派生的 Fernet 加密落库；`GET /api/settings/llm` 永不回显明文。
- 内置模型按起草、改写、标签与分类选路，变更连接地址须重新提供密钥。用量按实际请求记账，估算与实际费用分币种，缺失量保持未知。
- Cookie `cowrite_session` 强制 `HttpOnly` + `SameSite=Lax`；写操作校验 `X-Requested-With: cowrite`（或同源 Origin/Referer），Bot Token 仅限双鉴权接口。
- OIDC 白名单 `OIDC_ALLOWED_SUBS` / `OIDC_ALLOWED_EMAILS` 全空时必须 fail-closed 拒绝登录。
- Docker 镜像以非 root UID/GID `10001:10001` 运行，默认 `COWRITE_AUTH_MODE=password`。

## 7. UI 与交互红线

- 温暖克制纸墨色系，国内可达系统中文无衬线字体栈，**严禁引用外部字体 CDN**。
- **严禁使用 Emoji 充当图标**，统一使用 `AppIcon.vue` 定制线性 SVG。
- **严禁使用低对比度浅灰正文**（确保对比度 `>= 4.5:1`，使用 `#57534E` / `#6B7280` 等）。
- **鼠标/触屏点击控件严禁出现焦点外框**（指针事件脚本禁止 `.focus()`，`:focus-visible` 仅限纯键盘导航）。
- Tailwind 3 保持 `corePlugins: { preflight: false }`，避免破坏编辑器排版与默认样式。
- 列表页顶部不放平铺标签胶囊（折叠置于左侧栏「文件夹」下方与手机抽屉），禁止嵌套双滚动条；4 视口（`1440`/`1024`/`390`/`320`）零横向溢出，移动端按钮 `>= 44×44px`。

## 8. 文档组织与协同红线

- 文件夹最多 2 级，仅限管理员在网页端手动新建/重命名/删除；Bot `folder_path` 仅匹配已有目录，未命中返 `400 folder_not_found`。
- 参考起草仅由管理员主动选择和通读定稿。所选版本、接收服务或完整性发生变化时，须重新核对后才能生成独立草稿。
- 标签去重最多 8 个；异步 AI 自动打标写前二次校验 `tags_json == '[]'` 且仅自增 `sync_version`，不污染正文 `content_revision`。
- 发给外部 Agent 的接入 Prompt 严格遵守单一事实源（SSOT）：只留 4 行极简自举引导，不把 `README.md` 内容复读进 Prompt，绝不包含明文 Token。
- 变更 CLI 前须同步 `cli/` 与 `backend/app/cli_assets/` 并保持 SHA-256 完全一致。

## 9. 容器部署与开源署名规范

- 镜像采用多阶段构建（`node:20-alpine` + `python:3.11-slim`），以非 root `10001:10001` 运行并内建 `/api/healthz` `HEALTHCHECK`。
- 默认 `docker-compose.yml` 仅绑定 `127.0.0.1:8092:8092` 并挂载 `./data:/data`，零外部数据库或对象存储依赖。
- 仓内提交署名统一使用 `lhong <64522453+kbtime@users.noreply.github.com>`；对外开源发布前须完成隐私禁词终扫与人工批准。
- 版权与品牌署名固定为「双写 CoWrite · 廖宏（lhong）独立开发 · 公众号：宏大大的AI幻觉 · Apache-2.0」。
- 仓库在验收终审完成前保持 `PRIVATE` 私有状态，严禁擅自切换为公开。

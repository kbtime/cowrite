# 双写（CoWrite）系统架构说明（v1.0.0）

## 1. 总体拓扑

```text
浏览器 / 外部 AI Agent (cowrite.py)
            │  HTTP / HTTPS
            │  • local 模式：仅限 127.0.0.1 / localhost / ::1 免登直连（仍校验 CSRF 防护）
            │  • password 模式：Cookie Session 或 Bearer cw_***
            ▼
┌─────────────────────────────────────────────┐
│ CoWrite 服务进程（Docker 默认 UID/GID 10001） │
│  ┌───────────────────────────────────────┐  │
│  │ FastAPI + Uvicorn (cowrite-server)    │  │
│  │  • 运行时 BASE_PATH 路由与 HTML 注入   │  │
│  │  • /api/auth  (Session/Setup/OIDC)    │  │
│  │  • /api/settings/llm (Fernet 加密)    │  │
│  │  • /api/tokens (cw_ SHA-256)          │  │
│  │  • /api/docs /folders /sync /cli      │  │
│  │  • 托管 frontend/dist 静态资源         │  │
│  └───────────────┬───────────────────────┘  │
│                  ▼                          │
│         ${DATA_DIR}/cowrite.db (SQLite WAL) │
│         ${DATA_DIR}/.secret_key (0600)      │
└─────────────────────────────────────────────┘
```

## 2. 数据库核心表（`backend/migrations/0001_init.sql`）

- **账号与会话**：`users`、`sessions`、`login_failures`、`oidc_states`、`app_settings`、`agent_tokens`。
- **文档与组织**：`doc_folders`（最多 2 级，根/子级 `lower(name)` 唯一索引）、`docs`（3 态：`pending_review` / `revising` / `finalized`，含 `content_revision` 与 `sync_version` 双轨版本）。
- **协同与审计**：`doc_annotations`、`doc_proposals`（显式记录 `annotation`/`mark`/`quote`/`full_doc` 提案来源与状态）、`doc_snapshots`、`doc_undo_steps`。

## 3. 双轨版本同步协议

- `content_revision`：仅在正文、标题、基线或定稿内容实质变化时递增；前端自动保存与编辑冲突校验基于该字段。
- `sync_version`：除正文变化外，也在新增/修改批注、外部 Agent 提交提案、异步 AI 自动打标、目录与标签更新时递增。
- 列表页通过 `GET /api/sync`（聚合计数与版本摘要）探测变化；文档页通过 `GET /api/docs/{id}/sync?since_content_rev=&since_sync_ver=` 按需增量拉取，避免无意义全文重传打断编辑光标。

## 4. 单镜像运行时 `BASE_PATH` 机制

1. 前端构建阶段 `vite.config.ts` 设置 `base: '/__COWRITE_BASE__/'`，所有路由视图静态导入以消除动态 chunk 基址偏差。
2. 后端启动时校验并规范化 `BASE_PATH`（默认 `""`，例如 `/cowrite`）。
3. 业务 API 挂载在 `{BASE_PATH}/api`，静态资源挂载在 `{BASE_PATH}/assets`，根路径 `/api/healthz` 始终保留返回 `200`。
4. 托管 `index.html` 时将 `/__COWRITE_BASE__/` 替换为 `{BASE_PATH}/`，并在 `</head>` 前安全注入 `window.__COWRITE_CONFIG__`（转义 `</` 防脚本闭合注入）。
5. 前端通过 `runtimeConfig.ts` 的 `apiUrl()` 与 Vue Router base 自动适配任意挂载路径。

## 5. 安全设计

- **本机模式 Fail-Closed 护栏**：`COWRITE_AUTH_MODE=local` 时强制校验监听地址属于 `127.0.0.1` / `localhost` / `::1`，若设为 `0.0.0.0` 或其他非回环地址则直接拒绝启动；即使在 `local` 模式下仍强制校验 CSRF 头（或同源 Origin/Referer），且携带 Bearer Token 的请求仍禁止访问设置/Token/文件夹增删改端点。
- **密码哈希**：标准库 `hashlib.scrypt`（`n=16384, r=8, p=1, dklen=32`）+ 随机盐 + 恒时比对（含不存在用户 dummy 校验）。
- **LLM 密钥加密**：优先从 `APP_SECRET_KEY` SHA-256 派生 Fernet key；未配置则自动生成 32 字节密钥以 `0600` 原子写入 `${DATA_DIR}/.secret_key`。`GET /api/settings/llm` 永不返回明文 Key。
- **CSRF 与权限隔离**：浏览器写操作要求 `X-Requested-With: cowrite`（或同源 Origin/Referer）；Bot Token 仅支持 `docs:read` / `docs:write` 权限，仅能访问双鉴权文档/CLI/下载端点。
- **OIDC 安全**：仅在 `password` 模式下启用，使用 Discovery + PKCE S256 + `state`/`nonce` 一次性原子消费 + JWKS 签名校验；白名单均为空时 fail-closed 拒绝登录。

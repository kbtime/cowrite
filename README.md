# 双写（CoWrite）

简体中文 | [English](README.en.md)

面向人机协同审阅与修订 Markdown 文档的轻量级开源工作台 —— 划词标色批注、Agent 推送提案、红绿 Diff 逐段采纳与撤销、一键导出纯净 Markdown。

[项目文档](docs/README.md) · 安装部署、Agent 接入、开发与测试、发行记录和产品提案。

![双写（CoWrite）人机协同工作台与红绿 Diff 逐段采纳](docs/assets/workbench-diff.png)

## 核心特性

- **8 类语义审阅标记**：内置标红、标黄、标绿、加粗、斜体、下划线、波浪线、删除线 8 类标记，让修改意图可精准传递给大模型或外部 Agent；复制、下载或 `cowrite pull` 时默认一键剥离审阅彩标，交付纯净 Markdown。
- **定稿与继续修订**　点击「确认定稿」后，双写保存当前版本并切换到只读视图。点「继续修订」可接着编辑，原定稿保留在「历史版本」中。定稿不会自动下载文件。
- **同步与取回**　正文版本和协作状态分别同步。打开「更多」即可复制链接、复制纯净 Markdown、下载当前稿或刷新同步状态。用 `cowrite pull` 取回当前稿，加 `--final` 只取最近的定稿。
- **红绿 Diff 逐段取舍**：支持多段提案折叠未改动上下文、逐段勾选/采纳/跳过、每步快照一键撤销以及历史版本 Diff 对比。
- **修订记录与归属**　按待处理和已处理查看提案、手改、采纳与撤销。历史分别保留提案提交者、实际模型和采纳者，文档初始来源保持原值。
- **模型分工与定稿参考**　可分别设置起草、润色与标签分类的默认模型，按需切换本次使用的模型。起草前可按文件夹和标签选择定稿逐篇通读，正文与来源清单分开展示。
- **零外部中间件与双认证安全**：基于 FastAPI + SQLite WAL + Vue 3 + TipTap 构建，无需 Postgres、Redis 或对象存储。支持 `local`（本机免登 + 强制回环 Fail-Closed 护栏）与 `password`（`scrypt` 加盐哈希、Fernet 加密 LLM Key、SHA-256 `cw_` Token、非 root UID `10001`、可选 OIDC SSO 默认关闭）双模式。

## 完整闭环演示

![双写（CoWrite）人机双写闭环演示](docs/assets/demo.gif)

`文档列表 → 划词标记与批注 → 红绿 Diff 逐段采纳 → 一键撤销 → 下载纯净 .md`

## 双通道快速上手

### 方式一：本机无 Docker 1 分钟直跑（推荐个人使用）

无需服务器，无需 Docker，数据默认保存在 `~/.cowrite`：

```bash
# macOS / Linux（升级代码后自动按时间戳重编前端，也可传 --rebuild 强制重编）
./scripts/start-local.sh
```

```powershell
# Windows（PowerShell，可传 -Rebuild 强制重编前端）
.\scripts\start-local.ps1
```

脚本会自动创建独立虚拟环境、安装依赖、构建前端并启动于 `http://127.0.0.1:8092`。浏览器打开免登直用，本机 CLI 可免 Token 直连。

> 安全边界：`COWRITE_AUTH_MODE=local` 内置 Fail-Closed 护栏，仅允许绑定 `127.0.0.1` / `localhost` / `::1`，若配置为非回环地址将直接拒绝启动。

### 方式二：Docker Compose 服务器自托管（推荐团队部署）

```bash
cp .env.example .env
docker compose up -d
```

打开 `http://127.0.0.1:8092`，首次访问创建管理员账号即可使用。

- **数据卷与非 root 权限**：默认挂载命名卷 `cowrite_data:/data`，Docker 首启会自动继承镜像内 `/data` 的 `10001:10001` 属主；如需改用宿主机 bind-mount（`./data:/data`），请先执行 `mkdir -p data && chown 10001:10001 data`。
- **从 v1.0.0 / v1.0.1 升级**：旧部署原挂载 `./data:/data` 升级后不会自动读取旧目录，请选择其一并保留 `./data` 备份以便回退：
  1. 在 `docker-compose.yml` 中将卷改回 `- ./data:/data`（并确认 `chown -R 10001:10001 ./data`）；
  2. 或先 `docker compose down` 备份 `./data`，将 `cowrite.db`（及存在的 `-wal`/`-shm`）与 `.secret_key`（保持 `0600` 与 `10001:10001` 属主）一并复制到 `cowrite_data` 命名卷后启动，核验登录、历史文档与 LLM 配置后再清理备份。
- **无头初始化管理员**：在 `.env` 中设置 `COWRITE_ADMIN_USER` 与 `COWRITE_ADMIN_PASSWORD`（仅在 `password` 模式且数据库为空时生效）。
- **单镜像子路径挂载**：设置 `BASE_PATH=/cowrite` 即可挂载在子路径下，无需重新构建前端镜像。
- **可选 OIDC SSO**：仅 `password` 模式下生效，默认关闭；白名单（`OIDC_ALLOWED_SUBS` / `OIDC_ALLOWED_EMAILS`）为空时 Fail-Closed 拒绝登录。

## AI Agent 30 秒接入

在网页「设置 → Agent 接入与凭据」签发 `cw_` Token（`docs:read` / `docs:write`），在目标机器保存为 `0600` 文件后，将以下 4 行自举指令发给任意 Agent（不含明文 Token）：

```text
请接入 双写（CoWrite）文档 CLI（cowrite）：
1. 使用本机 Token（或我刚给你的 Token，立即存为 0600 文件，严禁回显或写入日志/代码仓），在请求头带 Authorization: Bearer <TOKEN> 拉取安装手册：https://你的域名/api/cli/README.md
2. 严格按 README.md 指引自行下载并安装 cowrite.py 与 SKILL.md。
3. 完成后执行 `cowrite check` 验通并回报就绪。
```

### 零依赖 CLI（全部 7 条命令）

单文件 Python 3.9+ `cli/cowrite.py`，仅使用标准库，零第三方依赖：

```bash
cowrite check
cowrite list [--q '关键词'] [--status pending_review|revising|finalized] [--tag '标签']
cowrite push --title '初稿标题' --file draft.md [--folder '已有大类'] [--tag '标签1,标签2']
cowrite read <url-or-id> [--save-md local.md] [--no-body] [--json]
cowrite propose <url-or-id> --mark 1 --text '修订建议' --note '原因'
cowrite propose <url-or-id> --quote '原文' --context-before '前文' --text '修订建议' --note '原因'
cowrite propose <url-or-id> --ann <ann_id> --file patch.md --note '原因'
cowrite propose <url-or-id> --full --file revised.md --note '全文修订'
cowrite meta <url-or-id> [--folder '已有大类' | --unfiled] [--tag '标签1,标签2' | --clear-tags]
cowrite pull <url-or-id> [--final] [-o out.md] [--force] [--keep-marks] [--stdout]
```

## 更多实景截图

### 文档列表：2 级文件夹 + 可折叠标签侧栏 + 3 态流转

![文档列表与目录标签侧栏](docs/assets/doc-list.png)

### 划词标色与批注浮条

![划词标记与批注单行浮条](docs/assets/selection-annotate.png)

### 系统设置：Agent 凭据与 4 行自举指令

![系统设置与 Agent 接入自举指令](docs/assets/settings-agent.png)

## 常用环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `HOST` | `127.0.0.1`（Docker `0.0.0.0`） | 监听地址。 |
| `PORT` | `8092` | 监听端口。 |
| `COWRITE_AUTH_MODE` | `local`（Docker `password`） | `local` 本机免登（强制回环）；`password` 登录与 Token。 |
| `DATA_DIR` | `~/.cowrite`（Docker `/data`） | 运行数据目录（存放 `cowrite.db` 与 `.secret_key`）。 |
| `DB_PATH` | `${DATA_DIR}/cowrite.db` | SQLite 数据库文件路径。 |
| `APP_SECRET_KEY` | 自动生成 | 加密 LLM API Key 的主密钥；留空自动生成 32 字节密钥存 `.secret_key`（`0600`）。 |
| `BASE_PATH` | `""` | 子路径前缀（如 `/cowrite`），留空部署在根路径 `/`。 |
| `PUBLIC_BASE_URL` | 空 | 对外访问基准地址，用于拼接 CLI 安装与分享地址；留空取浏览器当前 origin。 |
| `COWRITE_ADMIN_USER` / `COWRITE_ADMIN_PASSWORD` | 空 | `password` 模式下可选无头初始化管理员（库内无用户时生效）。 |
| `COOKIE_SECURE` | `false` | HTTPS 部署下设为 `true`。 |
| `LLM_BASE_URL` / `LLM_API_KEY` | 空 | 可选默认 OpenAI 兼容模型地址与密钥（也可在网页设置加密覆盖）。 |
| `LLM_FAST_MODEL` / `LLM_STRONG_MODEL` | `gpt-4o-mini` / `gpt-4o` | 默认快模型 / 强模型名称。 |
| `OIDC_ENABLED` | `false` | 可选 OIDC SSO 登录（仅 `password` 模式生效，白名单为空时 Fail-Closed）。 |

## 子路径反向代理示例（Nginx）

```nginx
location /cowrite/ {
    proxy_pass http://127.0.0.1:8092;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_buffering off;
}
```

## 本地开发与文档

```bash
# 后端测试与代码规范
cd backend && .venv/bin/pytest -v
uvx ruff check backend && uvx ruff format --check backend

# 前端测试与构建
cd frontend && npm ci && npm test && npm run build

# CLI 单元测试（Python 3.9+ 纯标准库）
python3 -m unittest discover -s cli -p 'test_*.py' -v
```

- [产品需求文档（PRD）](docs/PRD.md)
- [系统架构说明](docs/ARCHITECTURE.md)
- [测试与验收方案](docs/TEST_PLAN.md)
- [参与贡献指南（CONTRIBUTING）](CONTRIBUTING.md)
- [安全漏洞反馈（SECURITY）](SECURITY.md)

## 开源协议与署名

**由廖宏（lhong）独立开发 · 微信公众号：宏大大的AI幻觉 · [Apache-2.0](LICENSE)**

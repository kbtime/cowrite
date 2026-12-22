# 双写（CoWrite）独立开源版产品需求文档（PRD v1.0）

> **版本**：v1.0.0（Pure Open-Source 定稿版）  
> **作者**：廖宏（lhong）独立开发 · 微信公众号「宏大大的AI幻觉」  
> **协议**：Apache-2.0

## 1. 定位与核心差异化

双写（CoWrite）是面向**个人创作者、产品经理、讲师与小团队**的轻量级人机协同 Markdown 审阅修订工作台。

它补齐了「**AI 写初稿 → 人类标红批注 → AI / Agent 定点返修 → 红绿 Diff 逐段验收 → 导出纯净 Markdown**」的闭环：

1. **8 类语义审阅标记**：红字、黄底高亮、绿底、加粗、斜体、下划线、波浪线、删除线，让批改意图在导出前可读、可检索、可传递给 AI 或外部 Agent。
2. **双通道协同**：既可在网页端直连任意 OpenAI 兼容模型（快/强双模型流式修订），也可通过零依赖 CLI（`cowrite.py`）接入任意外部 AI Agent。
3. **双轨版本同步与精准取舍**：正文 `content_revision` 与协同 `sync_version` 解耦，外部 Agent 推提案不会打断人类正在编辑的正文；支持红绿 Diff 逐段采纳/跳过、每步快照一键撤销与历史版本对比。
4. **纯净独立开源**：零外部数据库、零 Redis、零对象存储、零私有平台耦合。

## 2. 三项定稿决策（老板已审定）

为了同时照顾「个人在自己电脑上零门槛开箱用」和「团队在服务器上安全自托管」，v1.0.0 正式拍板以下 3 项方案：

1. **双模式登录 + 默认关闭的可选单点登录**：
   - **本机模式（`COWRITE_AUTH_MODE=local`）**：在自己电脑上直接启动时默认开启，浏览器打开免登录直进文档列表、本机命令行工具免 Token 直连；内置**安全防误配护栏**——只要监听地址不是本机回环（`127.0.0.1` / `localhost` / `::1`），程序直接拒绝启动并提示切换密码模式。
   - **密码模式（`COWRITE_AUTH_MODE=password`）**：Docker 镜像与服务器部署默认开启，提供首次初始化管理员、`scrypt` 密码登录、CSRF 防护与 `cw_` Agent Token 权限隔离。
   - **可选 OIDC SSO**：默认完全关闭（普通用户无感），需要接入企业身份系统的团队可自行开启（内置 PKCE 与白名单 fail-closed 护栏）。
2. **通用交付出口替代私有同步目录，文档状态精简为 3 态**：
   - 移除私有落盘同步目录，改为人人都用得上的三件套：工作台顶栏一键 **「复制纯净 Markdown」**（自动剥离审阅彩标）、一键 **「下载 `.md`」**（默认剥离彩标、可选保留标记），以及 CLI 第 7 条命令 **`cowrite pull`**（把纯净或带标记文档拉取到任意本地路径或标准输出）。
   - 文档生命周期精简为清晰直观的 3 态：**待审阅（`pending_review`）→ 修订中（`revising`）→ 已定稿（`finalized`）**。
3. **本机无 Docker 一键启动 + Docker Compose 双通道**：
   - 提供 `pyproject.toml`（`cowrite-server` 启动命令）以及 `scripts/start-local.sh`（macOS / Linux）与 `scripts/start-local.ps1`（Windows）一键脚本，自动创建独立虚拟环境、安装依赖、构建前端并在 `http://127.0.0.1:8092` 启动（数据存 `~/.cowrite`）。
   - 同时保留极简 `Dockerfile` + `docker-compose.yml`，非 root UID `10001` 运行，单镜像支持运行时 `BASE_PATH`（默认 `/` 或如 `/cowrite`）。

## 3. 功能范围清单（v1.0.0）

| 模块 | 能力摘要 |
| --- | --- |
| 认证与安全 | `local` 本机免登（强制回环地址）与 `password` 登录/Token 双模式；`scrypt` 密码哈希与防爆破限频；可选 OIDC SSO（默认关闭）。 |
| AI 模型设置 | 网页配置任意 OpenAI 兼容 `base_url`、`api_key`（Fernet 加密落库、永不回显）、快模型/强模型；提供连通性测试；未配置时非 AI 能力 100% 可用。 |
| Agent 接入与凭据 | Token 关键词搜索、状态筛选、`10/20/50` 分页、新建一次性展示明文、吊销；仅支持干净的 `docs:read` / `docs:write` 权限；内置 4 行极简 SSOT 自举 Prompt 与 `0600` 落盘脚本。 |
| 文件夹与标签 | 左侧栏与手机抽屉「上文件夹、下标签」，保留最多 5 行常用标签（320px 短屏 2 行）与固定「查找全部标签」入口（桌面侧栏旁限高浮层、手机抽屉内切换选择页），沿用单选且标签区折叠时仍保留已选项与清除入口；最多 2 级文件夹且仅限管理员网页维护；Bot 传入不存在的 `folder_path` 返 `400 folder_not_found`；标签去重最多 8 个；异步 AI 自动打标 + 手动「AI 补标」。 |
| 审阅与修订工作台 | 8 类语义标记、YAML Frontmatter、划词批注/插入/删除/全文修订、手改追踪、右侧紧凑折叠修订卡片、持久「新推送」微标、顶栏同步状态点与手动刷新、红绿 Diff 逐段采纳/跳过、每步快照撤销、历史 Diff 抽屉、3 态状态切换。 |
| 交付与导出 | 顶栏一键「复制纯净 Markdown」、下载 `.md` 弹窗（默认剥离审阅彩标，可选保留标记），以及 CLI `cowrite pull`。 |
| 零依赖 CLI（7 命令） | 单文件 Python 3.9+ `cowrite.py`：`check` / `list` / `push` / `read` / `propose` / `meta` / `pull`；本机回环地址支持免 Token 直连，远程/密码模式使用 `0600` Token。 |

## 4. 非目标（v1.0.0 不包含）

- 多人实时协作光标（CRDT/OT）。
- 多租户组织架构与复杂 RBAC。
- 内置向量库/RAG 检索中台或外部文件网盘服务。
- 宿主机私有同步目录落盘或历史内部表结构兼容迁移。

## 5. 定稿版本留存与按需取回行为约定

1. **统一写入与原子存档**：`PATCH /api/docs/{id}/status` 与 `PATCH /api/docs/{id}` 在 `status=finalized` 时走同一套版本校验、待处理项防护与事务存档逻辑。正文同时变更时，先保存请求中的新标题/正文/富文本结构，再在同一事务内写入 `doc_snapshots(trigger='finalized')`（复用单篇连续 `version_no`，`summary="确认定稿"`）；仅定稿或继续修订不增加 `content_revision`，不重置 `base_content_md`，仅递增 `sync_version`。
2. **待处理项与版本冲突防护**：未处理批注或待验收提案沿用 `pending_count` 口径。存在待处理项且未带 `confirm_pending=true` 时返回 `409 pending_review_items`（不会自动采纳、驳回或丢弃批注）；显式 `confirm_pending=true` 须同时携带 `content_revision` 与 `sync_version`（缺失返 `422 version_required`），正文变化返 `409 revision_conflict`，纯同步版本变化返 `409 sync_conflict`。重复提交同一已定稿内容不重复写快照，过期 `sync_version` 重试被拒绝。无版本旧式纯状态请求在无待处理项时保持兼容。
3. **继续修订与旧版定稿留存**：定稿后可显式切回 `revising`，或真实修改标题/正文/富文本结构、新增批注、提交提案时自动回到 `revising`；仅改标签或文件夹不改变定稿状态。草稿改动不会覆盖旧定稿快照；恢复历史版本先做 `before_restore` 备份且恢复结果为修订稿。既有库中仅有 `status='finalized'` 而无定稿快照的旧文档，仅通过幂等前向 SQL 迁移 `0002_finalize_snapshots.sql` 留存为 `trigger='finalized'`、`summary="旧版定稿留存"`，仅记录实际留存时间，不修改原正文也不编造过去签认时间。
4. **显式取回与权限边界**：文档详情、列表与 `/api/docs/{id}/sync` 返回 `latest_final_version`（正整数或 `null`）。`GET /api/docs/{id}/finals/latest/download` 沿用文档只读权限（支持管理员网页端与 `docs:read` Token）；`GET /api/docs/{id}/finals/{snapshot_id}/download` 沿用历史记录管理员网页端权限（拒绝 Bot Token）。两条接口仅返回该文档 `trigger='finalized'` 的快照，缺失、普通历史或跨文档 ID 均返 `404 final_not_found`，不回退工作稿；沿用 `strip_marks`、文件名安全规则与子路径 `BASE_PATH`。原 `/download` 与 `cowrite pull` 默认仍取当前稿，新增 `cowrite pull --final` 显式取最近定稿且不静默回退。
5. **精简工作台与只读定稿态**：桌面端收起平铺大号按钮与独立元信息行，手机端取消底栏并将修订计数移至正文工具行右端；状态菜单仅提供「待审阅 / 修订中」，「确认定稿」为唯一右端主按钮，先刷出并串行等待标题与源码最后输入保存成功后才提交定稿。复制链接（保持规范 `BASE_PATH/doc/<doc_id>`）、复制纯净 MD、下载当前稿（仍可选纯净/保留标记）、同步时间与手动刷新收归「更多」。定稿成功后显示「已定稿 vN」（复用真实 `latest_final_version`），主按钮原位切换为「继续修订」，编辑切为「正文」，标题/正文/源码进入界面只读可复制态（远端定稿且本地有未保存修改时保留可编辑并提醒）；历史抽屉区分定稿与普通快照，支持「全部 / 仅定稿」筛选、全文预览/对比及选中定稿单独下载，恢复前备份与二次确认不变。

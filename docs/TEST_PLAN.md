# 双写（CoWrite）测试与验收方案（v1.0.0）

## 1. 自动化测试矩阵

| 层级 | 命令 | 核心覆盖范围 |
| --- | --- | --- |
| 后端单测与集成 | `cd backend && .venv/bin/pytest -v` | `local` 模式免登/CLI 免 Token/回环 Fail-Closed 拒绝 `0.0.0.0` 启动；`password` 模式首次初始化/无头初始化/登录/限频/退出/CSRF；OIDC Discovery/白名单 fail-closed/回调校验/防循环；Fernet 加密 LLM 配置/永不回显/连通性测试；Token 筛选/分页/`cw_` 前缀/`docs:read`/`docs:write` 严格校验；文档 CRUD/3 态流转/8 类标记/批注/提案/逐段采纳/每步撤销；2 级文件夹与 Bot `400 folder_not_found`；异步自动打标写前空校验与仅增 `sync_version`；纯净 `.md` 下载（`strip_marks=1|0`）；`BASE_PATH=/cowrite` 注入；CLI 资产 SHA-256 一致性。 |
| 后端代码规范 | `uvx ruff check backend && uvx ruff format --check backend` | 语法、安全规则、导入排序与格式检查零报错。 |
| 前端单测与构建 | `cd frontend && npm test && npm run build` | Vitest 核心逻辑与组件测试（`stripReviewMarks`、3 态 `listState`、Diff 与逐段采纳撤销、组织侧栏与标签折叠搜索、实时同步、CLI 指引脱敏、`local`/`password` 顶栏模式切换、OIDC 登录防循环）；`vue-tsc --noEmit` 类型校验与 Vite 生产构建。 |
| CLI 单元测试 | `python3 -m unittest discover -s cli -p 'test_*.py' -v` | 链接/ID 解析（根路径、`/cowrite`、纯 ID）；Token 优先级与 POSIX 权限警告/零回显；回环地址免 Token 直连；全部 7 条子命令（含 `pull` 默认文件名防穿越、`-o` 文件/目录、`--keep-marks --stdout`）与错误码（含 `400 folder_not_found`）。 |

## 2. 本机本地化端到端实测

使用独立本机目录（如 `~/.cowrite-local-verify`）以 `COWRITE_AUTH_MODE=local HOST=127.0.0.1 PORT=8092` 启动常驻 `cowrite-server`：

1. 验证 `/api/healthz -> 200`、`/` 与全部静态 JS/CSS 资源 `200`、`/api/auth/session` 返回 `auth_mode: "local"` 与 `authenticated: true`。
2. 清除 Token 环境变量后实测 CLI 全部 7 条命令：`check -> push -> list -> read -> propose --quote -> meta --tag -> meta --folder __nonexistent__(400) -> pull`。
3. 校验下载的纯净 Markdown 不含 review HTML 标签，`pull --keep-marks --stdout` 正常返回。
4. 预置演示文件夹与带多段红绿 Diff 待验收提案的演练稿，供人工在浏览器开箱验收：免登进入、文件夹与标签、8 类划词标记与批注、红绿 Diff 逐段采纳/跳过与一键撤销、一键复制纯净 Markdown 与下载 `.md`。

## 3. 安全与视觉终扫

- 隐私与去耦合禁词扫描全仓 0 命中。
- `frontend/src` 检查零低对比度浅灰正文、零外部字体服务引用、零 Emoji 图标。
- `git log --format='%an <%ae>'` 仅含规范署名。
- 仓库在老板验收拍板前保持 `PRIVATE` 私有状态。

## 4. 文档列表标签筛选验收（v1.2.0 / Issue #9）

- **边界与排序**：使用合成数据覆盖 `0 / 5 / 8 / 10 / 11 / 120 / 500` 个标签，验证空态、固定入口、最多 5 行常用标签（`320×568` 短屏 2 行）、关联文档数降序与中文名称同数排序，以及分页/状态切换不改变当前目录与标题范围内的候选集合。
- **搜索与单选语义**：支持留空浏览至最后一项、中文片段及英文不分大小写子串搜索、长名称多行完整显示与无结果「清空搜索」；输入关键词不改动文档列表条件；低频已选占首行去重，范围无匹配时仍可见可清且计数归零、不虚增总数；折叠「标签」区仍保留已选项与清除键；桌面整个边栏收起保留可清除标签胶囊。
- **桌面浮层与键盘/IME**：侧栏旁限高浮层（宽 `344px`、最高 `460px`），仅结果区滚动，适配视口边界不裁剪、不挤压文档列表；支持点外关闭、上下键与回车选择、`Esc` 关闭并把焦点还回入口（鼠标关闭不拉焦点），组词合成中不误提交或误关。
- **手机单抽屉与窄屏适配**：复用「目录与筛选」底部抽屉单层切换选择页，选中即生效且抽屉不收起，支持返回、完成与关闭；原筛选入口显示当前标签并提供无嵌套 `<button>` 的独立清除键（`>= 44×44px`）；离页/卸载/重开复位 IME 组合态；`320×568` 标题旁入口完整显示「查找全部标签」（120 与 500 项均不截断）；键盘压缩高度下搜索、返回、关闭、完成与可滚动结果区仍可达；`1440 / 1024 / 390 / 320` 宽度无横向溢出。
- **合成样例截图**（均为合成数据；窄屏为 Chromium 视口仿真，未做真机软键盘实测）：
  - 桌面端查找全部标签浮层（`1440×900`）：[`./assets/tag-picker.png`](./assets/tag-picker.png)
  - 窄屏抽屉紧凑标签区（`320×568`、120 项）：[`./assets/tag-picker-compact.png`](./assets/tag-picker-compact.png)

## 5. 「全部采纳」常驻空态验收（v1.2.1）

- **常驻与空态**：在修订记录顶部 `co-batch-actions` 行常驻唯一的原生 `disabled`「全部采纳」按钮，桌面端与手机抽屉共用同一逻辑；空文档、仅普通待处理批注、全部已采纳/已驳回时左侧显示「暂无待验收建议」，隐藏「全部驳回」，禁用态保持中性灰且悬停不变橙。
- **恢复与失效保护**：收到有效待验收建议后恢复为「待验收 N 条」并重新可用，处理完毕后回到空态置灰；当全部 `proposed` 建议锚点失效时，左侧提示「原文已变，无法采纳」，保留「全部驳回」可用，「全部采纳」保持禁用并维持原有 `batchAcceptDisabled`、`onBatchAccept` 与跳过/映射异常提示。
- **合成样例截图**（均为合成数据；窄屏为桌面浏览器视口仿真，未做真机实测）：
  - 桌面端空态（`1440` 宽）：[`./assets/batch-accept-empty.png`](./assets/batch-accept-empty.png)
  - 窄屏抽屉空态（`320` 宽，浏览器模拟）：[`./assets/batch-accept-compact.png`](./assets/batch-accept-compact.png)

## 6. 定稿版本留存与按需取回验收（后端与 CLI）

- **双路径原子性与不变量**：覆盖 `PATCH /api/docs/{id}/status` 与 `PATCH /api/docs/{id}`（纯定稿及正文/标题/标记同步定稿），验证 `trigger='finalized'` 快照复用 `version_no`、`base_content_md` 与 `manual_diffs` 保留、`content_revision` 与 `sync_version` 语义正确，以及快照写入失败时的全事务回滚。
- **防护与幂等重试**：覆盖 `open` 批注与 `proposed` 提案（含全文提案）未确认返 `409 pending_review_items`、`confirm_pending=true` 缺版本返 `422 version_required`、正文变更返 `409 revision_conflict`、同步变化返 `409 sync_conflict`、确认后批注原样保留、重复定稿不新增快照且不虚增 `sync_version`、过期重试被拒、无版本旧式请求在无待处理项时兼容。
- **继续修订、二次定稿与下载防冒充**：覆盖修改标题/正文/富文本/批注/提案回到 `revising` 而改标签/目录保持 `finalized`、草稿不覆盖旧定稿、二次定稿保留旧版、恢复历史先备份且回到 `revising`；覆盖未定稿、普通历史（`initial`/`manual`/`before_*`）、跨文档定稿 ID 返回 `404 final_not_found`；覆盖密码模式与本机模式下管理员 Cookie、`docs:read`/`docs:write` Token 与未登录的权限矩阵、`strip_marks=1|0`、危险文件名清洗与 `BASE_PATH=/cowrite` 子路径。
- **旧版留存迁移**：构造仅含 `0001_init.sql` 的合成旧库，验证幂等前向 SQL 迁移 `0002_finalize_snapshots.sql` 留存 `summary='旧版定稿留存'`、不改动旧正文、记录真实留存时间而非过去签认时间，且重复执行不重复插入。
- **CLI 与资产校验**：覆盖 `cowrite pull --final`（含 `-o`、`--force`、`--keep-marks`、`--stdout`、`--json`、子路径），验证服务端 `404 final_not_found` 时直接报错退出且绝不静默回退 `/download` 或写入文件；覆盖 `cowrite read` 展示与透出 `latest_final_version`；校验 `cli/` 与 `backend/app/cli_assets/` 三对文件 SHA-256 逐字节一致。
- **范围说明**：后端、迁移、CLI 已完成专项测试；前端已完成工作台精简工具栏、确认定稿闭环、只读定稿态与历史筛选下载的 Vitest 回归覆盖（`finalize-workbench.test.ts` 及受影响用例）。真实浏览器全链路及 `1440/1024/390/320` 视口视觉与触控热区实测由独立 QA 统一执行。

## 7. 工作台确认定稿与精简工具栏前端回归（Vitest）

- **定稿闭环与防错**：覆盖标题与源码 300ms 缓冲输入先 flush + 串行保存后定稿、连续点击防重、保存失败/冲突/远端新正文阻断定稿、待处理项弹窗展示服务器 `pending_count`/`open_count`/`proposed_count` 与取消/确认（固化 `content_revision` + `sync_version` + `confirm_pending: true`，不修改批注）、确认期间 `sync_conflict` 取消不自动补签。
- **状态与只读保护**：覆盖状态菜单不含单独「已定稿」、展示真实 `latest_final_version`（含超三位 `v1234` 与不误用 `snapshot_count`）、定稿后「编辑」变「正文」且标题/源码/修订栏只读可查看复制、引导「继续修订」、`/sync` 同步最近定稿号以及远端定稿时保护本地未保存稿。
- **工具栏、历史与子路径**：覆盖长标题/长自定义 Agent 来源/8 标签、「更多」桌面浮层与手机抽屉（复制链接规范 `BASE_PATH/doc/<id>`、复制纯净 MD、下载 `.md`、同步刷新）、`Esc` 仅键盘态还焦点与点外关闭、`CoTagInput` 中文组词保护、历史抽屉「全部/仅定稿」筛选、旧版定稿留存标注与仅定稿显示 `下载 vN`（含 `/cowrite` 子路径）。
- **定稿后撤销与历史恢复防写保护**：覆盖直接定稿、确认待处理项定稿、远端元数据同步进入定稿后清除旧撤销条且不复活，定稿请求进行中与已定稿时禁用按钮并拦截 `undoLastAccept` 避免误发 `/restore`（取消或失败且仍在修订时保留合法撤销）；覆盖历史抽屉在当前文档已定稿或定稿中时提示先「继续修订」、禁用恢复并自动关闭或拦截已打开确认弹窗（预览/对比/筛选/下载不受影响），以及「继续修订」后允许恢复选中的历史定稿并走原有备份确认流程。

## 8. 定稿工作台浏览器验收（v1.3.0）

在本地子路径部署中使用合成数据。桌面视口为 1440 × 900 和 1024 × 768，手机采用 Chromium 390 × 844 和 320 × 568 视口模拟。未进行真机测试。

- 定稿前保存最后输入。仍有待处理建议时可返回处理，明确确认后只保留当前正文。检查没有触发下载或自动采纳。
- 让一个窗口延迟收到旧定稿状态。较新的修订状态和有效撤销应保留。真正收到定稿后，撤销和已打开的恢复确认框都应关闭。
- 继续修订并恢复历史后，核对恢复前备份与定稿。先前下载的定稿和重新取回的同一定稿应逐字节一致。
- 顶栏只显示一个状态和一个主操作。手机历史抽屉中的版本与预览均可滚动到底，下载和恢复按钮无遮挡。

[桌面工具栏](assets/finalize-workbench.png) · [手机历史版本](assets/finalize-history-mobile.png)

## 9. 列表手动刷新按钮内五态反馈验收（v1.3.2）

- **按钮内五态与尺寸**：手动刷新反馈从列表顶部公共 `.co-notice` 迁入原刷新按钮内，不改变按钮与列表布局位置；固定桌面 `74×40px`、手机及粗指针 `74×44px`（含 `1px` 实线边框、圆角 `8px`、`13px` 字），结果态左右内边距 `8px`。
  - 默认：刷新图标 + `刷新`；请求中：图标旋转并禁用防重。
  - 无变化：隐藏图标，浅绿底深绿字 `已是最新`，显示 `1500ms` 后恢复。
  - 有更新：隐藏图标，浅绿底深绿字 `已刷新`，显示 `1500ms` 后恢复。
  - 失败（含离线点击前与请求中断网）：隐藏图标，浅红底深红字 `点击重试`，显示 `3000ms` 且可立即重试。
- **悬停、读屏与静默轮询**：结果态悬停保持状态色不回落为琥珀色；失败态按钮 `aria-label` 与常驻 `role="status"` `aria-live="polite"` 区域提示「刷新失败，点击重试」；自动轮询保持完全静默，忽略中止（`AbortError`）与过期响应，连续点击重置计时器，卸载清理计时器；不影响复制链接、上传、删除、文件夹等既有提示。
- **验证边界**：定向 Vitest、版本一致性断言、前端构建、CLI 三对资产逐字节一致性及脱敏/hygiene 检查均已通过；未进行真机测试与读屏软件实听，未连接或发布生产环境。

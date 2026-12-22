---
name: cowrite-doc
description: 通过零依赖 CLI `cowrite` 读写双写（CoWrite）协同审阅文档：推稿、读批注/标记、按标记或原文提交局部/全文修订提案、归类标签、拉取纯净 Markdown。
---

# 双写（CoWrite）Agent 协同技能

## 配置约定

- 服务地址：`COWRITE_BASE_URL`（默认 `http://127.0.0.1:8092`；子路径部署带前缀如 `https://your-host/cowrite`）或 `--base-url`。
- 凭据：
  - **本机模式（`127.0.0.1` / `localhost` / `::1`）**：若未配置 Token，CLI 可免 Token 直连；若服务端处于密码模式，则须携带 Token。
  - **密码模式 / 远程服务**：`~/.config/cowrite/token`（权限 `0600`），或环境变量 `COWRITE_TOKEN` / `--token-file`。**严禁打印或记录 Token 明文。**

## 常用 7 条命令

收到 `/coauthor/doc/doc_123456` 或旧版 `/coauthor/doc_123456` 格式的完整链接时，可直接用作 `<url-or-id>`。沿用已配置的服务地址。

```bash
cowrite check
cowrite list [--q '关键词'] [--status pending_review|revising|finalized] [--tag '标签']
cowrite push --title '标题' --file draft.md [--folder '已有大类'] [--tag '标签1,标签2']
cowrite read <url-or-id> [--save-md out.md] [--no-body] [--json]
cowrite propose <url-or-id> --mark <序号> --text '替换文字' --note '修改说明'
cowrite propose <url-or-id> --quote '原文片段' [--context-before '前文'] --text '替换文字' --note '修改说明'
cowrite propose <url-or-id> --ann <ann_id> --file patch.md --note '修改说明'
cowrite propose <url-or-id> --full --file revised.md --note '全文修订说明'
cowrite meta <url-or-id> [--folder '已有大类' | --unfiled] [--tag '标签1,标签2' | --clear-tags]
cowrite pull <url-or-id> [--final] [-o out.md] [--force] [--keep-marks] [--stdout]
```

## 重要约束

1. 收到带标记或批注的文档时，先 `cowrite read <id> --json` 检查 `mark_semantics`、`semantic_marks` 与 `annotations`；每条标记携带当前生效的 `label` 与 `instruction`，请严格按自定义指令提交局部提案（`--ann` / `--mark` / `--quote`），指令留空的标记仅作视觉强调（除非另有批注无需改写），避免无故提交全文覆盖。
2. 文件夹仅限人类管理员在网页端维护；若 `push`/`meta` 返回 `folder_not_found`，留为未归档或仅打标签，提醒用户先建目录。
3. 标签最多 8 个，尽量复用已有标签。
4. `cowrite pull` 默认取当前工作稿；取已确认定稿时须显式传 `--final`（无定稿直接报错，不会静默回退为工作稿）。默认剥离审阅彩标输出纯净 Markdown，且默认不覆盖已存在的本地文件（显式覆盖需加 `--force`）。

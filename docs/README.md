# 双写（CoWrite）项目文档

## 安装与部署

- [快速上手](../README.md#双通道快速上手)介绍本机无 Docker 启动和 Docker Compose 自托管。
- [常用环境变量](../README.md#常用环境变量)说明数据目录、认证模式和子路径等配置。[反向代理示例](../README.md#子路径反向代理示例nginx)提供 Nginx 子路径配置。

## Agent 与命令行

- [Agent 接入](../README.md#ai-agent-30-秒接入)说明如何签发访问凭据并引导外部 Agent 安装 CLI。
- [CLI 安装与使用手册](../cli/README.md)提供各平台的安装指令、本机免 Token 用法和七条命令的示例。
- [Agent 协同技能](../cli/SKILL.md)说明 Agent 如何读稿、提交提案和取回定稿。

## 开发与维护

- [参与贡献指南](../CONTRIBUTING.md)说明开发检查和提交 PR 的流程。
- [项目开发约定](../AGENTS.md)记录目录结构、API 约定和安全边界。
- [安全政策](../SECURITY.md)说明如何私下报告漏洞。

## 已发布版本

- [v1.4.0 发行说明](https://github.com/kbtime/cowrite/releases/tag/v1.4.0)介绍修订追溯、模型分工与定稿参考起草。
- [全部发行记录](https://github.com/kbtime/cowrite/releases)可按版本查阅变更和下载。

## 产品提案

- [交给 Agent，回到原文收稿](proposals/agent-handoff.md)是基于 v1.4.0 的 R1 提案，候选版本为 v1.5.0，尚未实现。

## 设计沿革与验收

- [产品需求文档](PRD.md)保留 v1.0 的产品定位，并补充后续版本的功能约定。
- [系统架构说明](ARCHITECTURE.md)记录 v1.0.0 的架构基线。当前工程约定见[项目开发约定](../AGENTS.md)。
- [测试与验收方案](TEST_PLAN.md)从 v1.0.0 的测试矩阵起记录各版本的回归场景和验收步骤。

## 更新文档

每次改动都在同一个 PR 中更新对应 Markdown。项目讨论留档时，记录日期、方案、取舍、结论或待决项，以及关联变更。公开提案放在 `docs/proposals/`，注明基准版本、候选版本和当前状态。从提案到实现，随进展更新状态并链接对应 PR 和发行说明。公开仓只收录可公开材料，内部讨论原稿与敏感信息保存在受控位置。新增公开文档时，在本页相应分类添加相对链接和简短说明。

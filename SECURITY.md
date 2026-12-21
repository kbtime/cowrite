# 安全政策（SECURITY）

## 支持版本

| 版本 | 安全修复支持 |
| --- | --- |
| `1.0.x` | 支持 |

## 私密漏洞报告

如果你在双写（CoWrite）中发现任何安全漏洞，**请勿通过公开 Issue 披露细节**。

请使用 GitHub Security Advisories 私密提交报告：

- https://github.com/kbtime/cowrite/security/advisories/new

报告中建议包含：

1. 漏洞类型与受影响版本；
2. 复现步骤或最小概念验证（PoC）；
3. 潜在影响范围与可能的修复建议。

我们将在确认收到后尽快评估、修复并协调披露。

## 安全设计摘要

- **本机模式 Fail-Closed**：`COWRITE_AUTH_MODE=local` 强制仅允许绑定回环地址（`127.0.0.1` / `localhost` / `::1`），并启用 Host 与跨站写请求（CSRF / `Sec-Fetch-Site` / `Origin` / `Referer`）校验。
- **密码与会话**：管理员密码使用 `hashlib.scrypt` 加盐哈希 + 恒时校验；会话 Cookie 强制 `HttpOnly` 与 `SameSite=Lax`（HTTPS 部署请启用 `COOKIE_SECURE=true`）。
- **密钥与凭据**：LLM `api_key` 使用 Fernet 加密存储且永不回显明文；Agent Token 以 `cw_` 为前缀，数据库仅保存 SHA-256 哈希，且仅限双鉴权接口（无法访问设置/凭据/文件夹管理）。
- **OIDC SSO**：默认关闭；开启时若白名单 `OIDC_ALLOWED_SUBS` 与 `OIDC_ALLOWED_EMAILS` 同时为空，将 Fail-Closed 拒绝登录。
- **容器隔离**：官方 Dockerfile 以非 root 用户 `10001:10001` 运行，默认仅绑定 `127.0.0.1:8092`。

---

*English summary: Please report security vulnerabilities privately via [GitHub Security Advisories](https://github.com/kbtime/cowrite/security/advisories/new) instead of opening public issues.*

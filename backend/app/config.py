"""Environment-based runtime settings for CoWrite."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BASE_PATH_RE = re.compile(r"^/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*$")
_LOOPBACK_HOST_HEADER_RE = re.compile(
    r"^(?:(?P<ipv6>\[::1\])|(?P<host>127\.0\.0\.1|localhost))(?::(?P<port>[0-9]{1,5}))?$",
    re.IGNORECASE,
)
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


IsolatedRunner = Literal["orca", "codex", "agy", "dsh"]
ISOLATED_MODELS: dict[IsolatedRunner, str] = {
    "orca": "gpt-6.2-sol",
    "codex": "gpt-6.2-sol",
    "agy": "gemini-helium",
    "dsh": "deepseek-v4-flash",
}


def normalize_base_path(raw: str | None) -> str:
    value = (raw or "").strip()
    if not value or value == "/":
        return ""
    if not value.startswith("/"):
        value = "/" + value
    value = value.rstrip("/")
    if not _BASE_PATH_RE.match(value):
        raise ValueError(f"Invalid BASE_PATH: {raw!r}. Expected empty or '/segment' format.")
    return value


def is_loopback_host(host: str | None) -> bool:
    cleaned = (host or "").strip().lower()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    return cleaned in LOOPBACK_HOSTS


def parse_loopback_host_header(raw_host: str | None) -> str | None:
    if not raw_host or not isinstance(raw_host, str):
        return None
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in raw_host):
        return None
    match = _LOOPBACK_HOST_HEADER_RE.match(raw_host)
    if not match:
        return None
    port_str = match.group("port")
    if port_str is not None:
        port_num = int(port_str)
        if str(port_num) != port_str or not (1 <= port_num <= 65535):
            return None
    host_part = (match.group("ipv6") or match.group("host")).lower()
    return f"{host_part}:{port_str}" if port_str is not None else host_part


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", extra="ignore", case_sensitive=False)

    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8092, ge=1, le=65535)
    cowrite_auth_mode: Literal["local", "password"] = Field(default="password")
    cowrite_orca_test_enabled: bool = False
    cowrite_isolated_runners: str = ""

    data_dir: Path = Field(default=Path("./data"))
    db_path: Path | None = Field(default=None)
    app_secret_key: SecretStr | None = Field(default=None)

    base_path: str = Field(default="")
    public_base_url: str = Field(default="")
    cookie_secure: bool = Field(default=False)
    session_ttl_days: int = Field(default=14, ge=1, le=90)

    cowrite_admin_user: str = Field(default="")
    cowrite_admin_password: SecretStr | None = Field(default=None)
    cowrite_admin_display_name: str = Field(default="管理员")

    oidc_enabled: bool = Field(default=False)
    oidc_auto_login: bool = Field(default=False)
    oidc_issuer: str = Field(default="")
    oidc_client_id: str = Field(default="")
    oidc_client_secret: SecretStr | None = Field(default=None)
    oidc_redirect_uri: str = Field(default="")
    oidc_scopes: str = Field(default="openid profile email")
    oidc_button_label: str = Field(default="使用 SSO 登录")
    oidc_allowed_subs: str = Field(default="")
    oidc_allowed_emails: str = Field(default="")

    llm_base_url: str = Field(default="")
    llm_api_key: SecretStr | None = Field(default=None)
    llm_fast_model: str = Field(default="gpt-4o-mini")
    llm_strong_model: str = Field(default="gpt-4o")
    llm_timeout_s: int = Field(default=90, ge=5, le=300)

    frontend_dist_dir: Path | None = Field(default=None)

    @field_validator("cowrite_auth_mode", mode="before")
    @classmethod
    def _clean_auth_mode(cls, value: str | None) -> str:
        return (value or "password").strip().lower()

    @field_validator("data_dir", mode="before")
    @classmethod
    def _expand_data_dir(cls, value: str | Path) -> Path:
        return Path(value).expanduser()

    @field_validator("base_path", mode="before")
    @classmethod
    def _clean_base_path(cls, value: str | None) -> str:
        return normalize_base_path(value)

    @field_validator("public_base_url", mode="before")
    @classmethod
    def _clean_public_url(cls, value: str | None) -> str:
        return (value or "").strip().rstrip("/")

    @property
    def isolated_runners(self) -> frozenset[str]:
        if not self.cowrite_isolated_runners.strip():
            return frozenset()
        runners = frozenset(part.strip() for part in self.cowrite_isolated_runners.split(","))
        if not runners.issubset({"orca", "codex", "dsh"}):
            raise ValueError("COWRITE_ISOLATED_RUNNERS 只接受逗号分隔的 orca,codex,dsh")
        return runners

    @model_validator(mode="after")
    def _validate_security(self) -> Settings:
        self.validate_runtime_security()
        return self

    def validate_runtime_security(self, bind_host: str | None = None) -> None:
        target_host = bind_host if bind_host is not None else self.host
        if self.cowrite_orca_test_enabled and (
            self.cowrite_auth_mode != "password" or not is_loopback_host(target_host) or self.public_base_url
        ):
            raise ValueError("Orca 合成测试要求密码模式、回环监听且不设置公开站点地址")
        if self.isolated_runners and (
            self.cowrite_auth_mode != "password" or not is_loopback_host(target_host) or self.public_base_url
        ):
            raise ValueError("本机隔离要求密码模式、回环监听且不设置公开站点地址")
        if self.cowrite_auth_mode == "local" and not is_loopback_host(target_host):
            raise ValueError(
                f"安全拒绝启动：COWRITE_AUTH_MODE=local 仅允许绑定本机回环地址（127.0.0.1 / localhost / ::1），"
                f"当前监听地址为 {target_host!r}。如需对外监听，请改用 COWRITE_AUTH_MODE=password。"
            )

    @property
    def resolved_db_path(self) -> Path:
        return self.db_path if self.db_path is not None else (self.data_dir / "cowrite.db")

    @property
    def resolved_frontend_dist(self) -> Path:
        if self.frontend_dist_dir is not None:
            return self.frontend_dist_dir
        return Path(__file__).resolve().parents[2].parent / "frontend" / "dist"

    @property
    def effective_public_base_url(self) -> str:
        if not self.public_base_url:
            return ""
        if self.base_path:
            parsed_path = urlsplit(self.public_base_url).path.rstrip("/")
            if parsed_path == self.base_path or parsed_path.endswith(self.base_path):
                return self.public_base_url
            return f"{self.public_base_url}{self.base_path}"
        return self.public_base_url

    @property
    def effective_api_base_path(self) -> str:
        return f"{self.base_path}/api" if self.base_path else "/api"

    @property
    def cookie_path(self) -> str:
        return self.base_path or "/"

    def review_url(self, doc_id: str) -> str:
        base = self.effective_public_base_url or self.base_path
        return f"{base}/doc/{doc_id}"

"""CLI server entrypoint (`cowrite-server`) with fail-closed loopback validation."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from pydantic import ValidationError

from app import __version__
from app.config import Settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cowrite-server",
        description="双写（CoWrite）服务端启动入口",
    )
    parser.add_argument("--version", action="version", version=f"cowrite-server {__version__}")
    parser.add_argument("--host", default=None, help="监听地址（默认取 HOST 或 127.0.0.1）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（默认取 PORT 或 8092）")
    parser.add_argument("--data-dir", default=None, help="数据目录（默认取 DATA_DIR 或 ~/.cowrite）")
    parser.add_argument(
        "--auth-mode",
        choices=("local", "password"),
        default=None,
        help="认证模式（local 仅限回环免登；password 启用登录与 Token）",
    )
    parser.add_argument("--base-path", default=None, help="可选子路径前缀，如 /cowrite")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    host = args.host if args.host is not None else os.environ.get("HOST", "127.0.0.1")
    port_raw = str(args.port) if args.port is not None else os.environ.get("PORT", "8092")
    data_dir = args.data_dir if args.data_dir is not None else os.environ.get("DATA_DIR", str(Path.home() / ".cowrite"))
    auth_mode = args.auth_mode if args.auth_mode is not None else os.environ.get("COWRITE_AUTH_MODE", "local")
    base_path = args.base_path if args.base_path is not None else os.environ.get("BASE_PATH", "")
    expanded_data_dir = str(Path(data_dir).expanduser())

    try:
        cfg = Settings(
            host=host,
            port=int(port_raw),
            data_dir=expanded_data_dir,
            cowrite_auth_mode=auth_mode,
            base_path=base_path,
        )
        cfg.validate_runtime_security(cfg.host)
    except (ValidationError, ValueError) as exc:
        print(f"启动失败：{exc}", file=sys.stderr)
        return 2

    os.environ["HOST"] = cfg.host
    os.environ["PORT"] = str(cfg.port)
    os.environ["DATA_DIR"] = str(cfg.data_dir)
    os.environ["COWRITE_AUTH_MODE"] = cfg.cowrite_auth_mode
    os.environ["BASE_PATH"] = cfg.base_path

    display_host = f"[{cfg.host}]" if ":" in cfg.host and not cfg.host.startswith("[") else cfg.host
    url_base = f"http://{display_host}:{cfg.port}{cfg.base_path or '/'}"
    print(f"双写 CoWrite v{__version__} 启动中")
    print(f"  访问地址：{url_base}")
    print(f"  认证模式：{cfg.cowrite_auth_mode}")
    print(f"  数据目录：{cfg.data_dir}")

    import uvicorn

    options = {"proxy_headers": False} if cfg.isolated_runners else {}
    uvicorn.run("app.main:app", host=cfg.host, port=cfg.port, **options)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

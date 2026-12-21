"""Shared pytest fixtures for CoWrite backend tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture()
def tmp_data_dir(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    return data


@pytest.fixture()
def fake_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (assets / "app-test.js").write_text("console.log('cowrite');", encoding="utf-8")
    (assets / "app-test.css").write_text("body{color:#1c1917;}", encoding="utf-8")
    (dist / "index.html").write_text(
        "<!doctype html><html><head><title>CoWrite</title>"
        '<script type="module" src="/__COWRITE_BASE__/assets/app-test.js"></script>'
        '<link rel="stylesheet" href="/__COWRITE_BASE__/assets/app-test.css">'
        '</head><body><div id="app"></div></body></html>',
        encoding="utf-8",
    )
    return dist


@pytest.fixture()
def make_client(tmp_data_dir: Path, fake_dist: Path):
    created: list[TestClient] = []

    def _factory(**overrides) -> TestClient:
        base_url = overrides.pop("base_url", None)
        settings = Settings(
            data_dir=overrides.pop("data_dir", tmp_data_dir),
            frontend_dist_dir=overrides.pop("frontend_dist_dir", fake_dist),
            **overrides,
        )
        app = create_app(settings)
        if base_url is None:
            base_url = "http://127.0.0.1:8092" if settings.cowrite_auth_mode == "local" else "http://testserver"
        client = TestClient(app, base_url=base_url)
        client.__enter__()
        created.append(client)
        return client

    yield _factory

    for client in created:
        client.__exit__(None, None, None)


def setup_and_login(
    client: TestClient,
    base_path: str = "",
    username: str = "admin",
    password: str = "AdminPass123",  # noqa: S107 - test helper fixture
):
    headers = {"X-Requested-With": "cowrite"}
    resp = client.post(
        f"{base_path}/api/auth/setup",
        json={"username": username, "display_name": "管理员", "password": password},
        headers=headers,
    )
    assert resp.status_code == 201, resp.text
    return headers

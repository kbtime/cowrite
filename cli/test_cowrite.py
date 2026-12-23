"""Unit tests for the zero-dependency cowrite CLI."""

from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CLI_DIR = Path(__file__).resolve().parent
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))

import cowrite  # noqa: E402


class TestCowriteCLI(unittest.TestCase):
    def test_parse_doc_id_variants(self) -> None:
        self.assertEqual(cowrite.parse_doc_id("doc_abc123"), "doc_abc123")
        self.assertEqual(cowrite.parse_doc_id("https://example.com/doc/doc_abc123"), "doc_abc123")
        self.assertEqual(cowrite.parse_doc_id("https://example.com/cowrite/doc/doc_xyz"), "doc_xyz")
        self.assertEqual(cowrite.parse_doc_id("http://127.0.0.1:8092/api/docs/doc_999"), "doc_999")
        with self.assertRaises(cowrite.CowriteError):
            cowrite.parse_doc_id("https://example.com/unknown/path")
        with self.assertRaises(cowrite.CowriteError):
            cowrite.parse_doc_id("../secret")

    def test_coauthor_review_links(self) -> None:
        base = "https://example.com/coauthor"
        for path in ("/doc/doc_123456", "/doc_123456", "/doc_123456/?view=1#note"):
            with self.subTest(path=path):
                self.assertEqual(cowrite.parse_doc_id(base + path), "doc_123456")

        for path in (
            "/coauthor/settings",
            "/coauthor/doc_",
            "/coauthor/doc_1/edit",
            "/coauthor/doc_1;extra",
            "/coauthor/doc_1%2Fedit",
            "/other/doc_1",
        ):
            with self.subTest(path=path), self.assertRaises(cowrite.CowriteError):
                cowrite.parse_doc_id("https://example.com" + path)

    def test_legacy_link_uses_configured_service(self) -> None:
        base = "http://127.0.0.1:8092/workspace"
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.dict(os.environ, {"HOME": tmp, "COWRITE_BASE_URL": base}, clear=True),
            mock.patch.object(cowrite, "_api_request", return_value={"id": "doc_123456"}) as request,
            mock.patch("sys.stdout", io.StringIO()),
        ):
            rc = cowrite.main(["read", "https://example.com/coauthor/doc_123456", "--no-body"])
        self.assertEqual(rc, 0)
        request.assert_called_once_with(base, None, "GET", "/api/docs/doc_123456", timeout=mock.ANY)

    def test_normalize_base_url_and_loopback(self) -> None:
        self.assertEqual(cowrite.normalize_base_url("http://127.0.0.1:8092/"), "http://127.0.0.1:8092")
        self.assertEqual(cowrite.normalize_base_url("https://host.test/cowrite/"), "https://host.test/cowrite")
        self.assertTrue(cowrite.is_loopback_url("http://127.0.0.1:8092"))
        self.assertTrue(cowrite.is_loopback_url("http://localhost:8092/cowrite"))
        self.assertTrue(cowrite.is_loopback_url("http://[::1]:8092"))
        self.assertFalse(cowrite.is_loopback_url("https://example.com"))
        with self.assertRaises(cowrite.CowriteError):
            cowrite.normalize_base_url("")
        with self.assertRaises(cowrite.CowriteError):
            cowrite.normalize_base_url("ftp://host.test")

    def test_load_token_permission_warning_and_anonymous_loopback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            token_path = Path(tmp) / "token"
            token_value = "cw_supersecret_value_12345"
            token_path.write_text(token_value + "\n", encoding="utf-8")
            os.chmod(token_path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IROTH)

            stderr = io.StringIO()
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("COWRITE_TOKEN", None)
                os.environ.pop("COWRITE_TOKEN_FILE", None)
                with mock.patch("sys.stderr", stderr):
                    loaded, src = cowrite.load_token(str(token_path))
            self.assertEqual(loaded, token_value)
            self.assertIn("file:", src)
            if os.name == "posix":
                self.assertIn("chmod 600", stderr.getvalue())
            self.assertNotIn(token_value, stderr.getvalue())

            # Anonymous allowed for loopback when no token exists anywhere
            with mock.patch.dict(os.environ, {"HOME": tmp}, clear=False):
                os.environ.pop("COWRITE_TOKEN", None)
                os.environ.pop("COWRITE_TOKEN_FILE", None)
                anon_tok, anon_src = cowrite.load_token(None, allow_anonymous=True)
                self.assertIsNone(anon_tok)
                self.assertEqual(anon_src, "local:anonymous")
                with self.assertRaises(cowrite.CowriteError):
                    cowrite.load_token(None, allow_anonymous=False)

    def test_env_token_precedence(self) -> None:
        with mock.patch.dict(os.environ, {"COWRITE_TOKEN": "cw_env_token"}, clear=False):
            tok, src = cowrite.load_token("/nonexistent")
            self.assertEqual(tok, "cw_env_token")
            self.assertEqual(src, "env:COWRITE_TOKEN")

    def test_cmd_check_and_subpath(self) -> None:
        captured: dict[str, object] = {}

        def fake_req(base_url, token, method, path, **kwargs):
            captured["url"] = f"{base_url}{path}"
            captured["method"] = method
            captured["query"] = kwargs.get("query")
            return {"total_count": 3, "items": []}

        buf = io.StringIO()
        with (
            mock.patch.dict(
                os.environ,
                {"COWRITE_TOKEN": "cw_tok", "COWRITE_BASE_URL": "http://127.0.0.1:8092/cowrite"},
            ),
            mock.patch.object(cowrite, "_api_request", side_effect=fake_req),
            mock.patch("sys.stdout", buf),
        ):
            rc = cowrite.main(["--json", "check"])
        self.assertEqual(rc, 0)
        self.assertEqual(captured["url"], "http://127.0.0.1:8092/cowrite/api/docs")
        out = json.loads(buf.getvalue())
        self.assertTrue(out["ok"])
        self.assertEqual(out["doc_count"], 3)
        self.assertNotIn("cw_tok", buf.getvalue())

    def test_cmd_check_default_loopback_without_token(self) -> None:
        captured: dict[str, object] = {}

        def fake_req(base_url, token, method, path, **kwargs):
            captured["base_url"] = base_url
            captured["token"] = token
            return {"total_count": 1, "items": []}

        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            clean_env = {"HOME": tmp}
            with (
                mock.patch.dict(os.environ, clean_env, clear=True),
                mock.patch.object(cowrite, "_api_request", side_effect=fake_req),
                mock.patch("sys.stdout", buf),
            ):
                rc = cowrite.main(["--json", "check"])
        self.assertEqual(rc, 0)
        self.assertEqual(captured["base_url"], "http://127.0.0.1:8092")
        self.assertIsNone(captured["token"])
        self.assertEqual(json.loads(buf.getvalue())["token_source"], "local:anonymous")

    def test_cmd_propose_modes(self) -> None:
        calls = []

        def fake_req(base_url, token, method, path, **kwargs):
            calls.append((method, path, kwargs.get("body")))
            if method == "GET":
                return {"id": "doc_1", "content_revision": 4}
            return {"id": "doc_1", "status": "revising", "content_revision": 4, "sync_version": 5}

        buf = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"COWRITE_TOKEN": "cw_tok", "COWRITE_BASE_URL": "http://127.0.0.1:8092"}),
            mock.patch.object(cowrite, "_api_request", side_effect=fake_req),
            mock.patch("sys.stdout", buf),
        ):
            rc = cowrite.main(
                ["propose", "http://127.0.0.1:8092/doc/doc_1", "--quote", "原句", "--text", "新句", "--note", "润色"]
            )
        self.assertEqual(rc, 0)
        self.assertEqual(calls[0][0], "GET")
        self.assertEqual(calls[1][0], "POST")
        self.assertEqual(calls[1][1], "/api/docs/doc_1/proposals")
        body = calls[1][2]
        self.assertEqual(body["proposals"][0]["quote_text"], "原句")
        self.assertEqual(body["proposals"][0]["text"], "新句")

    def test_cmd_meta_folder_not_found_message(self) -> None:
        def fake_err(base_url, token, method, path, **kwargs):
            raise cowrite.CowriteError(
                "文件夹不存在（请先由管理员在网页端创建该文件夹，CLI 不会自动建目录）",
                exit_code=1,
                status=400,
                code="folder_not_found",
            )

        buf = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"COWRITE_TOKEN": "cw_tok", "COWRITE_BASE_URL": "http://127.0.0.1:8092"}),
            mock.patch.object(cowrite, "_api_request", side_effect=fake_err),
            mock.patch("sys.stdout", buf),
        ):
            rc = cowrite.main(["--json", "meta", "doc_1", "--folder", "不存在目录"])
        self.assertEqual(rc, 1)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["error"], "folder_not_found")
        self.assertEqual(data["status"], 400)

    def test_list_status_rejects_removed_state(self) -> None:
        stderr = io.StringIO()
        with mock.patch("sys.stderr", stderr):
            with self.assertRaises(SystemExit) as ctx:
                cowrite.main(["list", "--status", "exp" + "orted"])
        self.assertEqual(ctx.exception.code, 2)

    def test_extract_download_filename_sanitizes_traversal(self) -> None:
        self.assertEqual(
            cowrite._extract_download_filename(
                'attachment; filename="fallback.md"; filename*=UTF-8\'\'%E6%BC%94%E7%A4%BA%E7%A8%BF.md',
                "doc_1",
            ),
            "演示稿.md",
        )
        self.assertEqual(
            cowrite._extract_download_filename('attachment; filename="../../etc/passwd"', "doc_1"),
            "passwd.md",
        )
        self.assertEqual(cowrite._extract_download_filename("", "doc_fallback"), "doc_fallback.md")

    def test_cmd_pull_variants(self) -> None:
        captured: list[dict[str, object]] = []

        def fake_dl(base_url, token, path, **kwargs):
            captured.append({"path": path, "query": kwargs.get("query")})
            md = "# 测试文档\n\n正文内容。\n".encode("utf-8")
            return md, "attachment; filename=\"doc.md\"; filename*=UTF-8''%E6%B5%8B%E8%AF%95%E6%96%87%E6%A1%A3.md"

        with tempfile.TemporaryDirectory() as tmp:
            cwd_before = os.getcwd()
            os.chdir(tmp)
            try:
                # 1) Default filename into cwd
                buf = io.StringIO()
                with (
                    mock.patch.dict(os.environ, {"HOME": tmp}, clear=True),
                    mock.patch.object(cowrite, "_api_download", side_effect=fake_dl),
                    mock.patch("sys.stdout", buf),
                ):
                    rc = cowrite.main(["--json", "pull", "http://127.0.0.1:8092/doc/doc_123"])
                self.assertEqual(rc, 0)
                default_target = Path(tmp) / "测试文档.md"
                self.assertTrue(default_target.is_file())
                self.assertEqual(captured[-1]["query"], {"strip_marks": 1})

                # 2) Explicit file path -o
                explicit_file = Path(tmp) / "sub" / "custom.md"
                with (
                    mock.patch.dict(os.environ, {"HOME": tmp}, clear=True),
                    mock.patch.object(cowrite, "_api_download", side_effect=fake_dl),
                    mock.patch("sys.stdout", io.StringIO()),
                ):
                    rc = cowrite.main(["pull", "doc_123", "-o", str(explicit_file)])
                self.assertEqual(rc, 0)
                self.assertTrue(explicit_file.is_file())

                # 3) Existing directory -o
                out_dir = Path(tmp) / "exports"
                out_dir.mkdir()
                with (
                    mock.patch.dict(os.environ, {"HOME": tmp}, clear=True),
                    mock.patch.object(cowrite, "_api_download", side_effect=fake_dl),
                    mock.patch("sys.stdout", io.StringIO()),
                ):
                    rc = cowrite.main(["pull", "doc_123", "-o", str(out_dir)])
                self.assertEqual(rc, 0)
                self.assertTrue((out_dir / "测试文档.md").is_file())

                # 4) --keep-marks --stdout
                out_buf = io.StringIO()
                with (
                    mock.patch.dict(os.environ, {"HOME": tmp}, clear=True),
                    mock.patch.object(cowrite, "_api_download", side_effect=fake_dl),
                    mock.patch("sys.stdout", out_buf),
                ):
                    rc = cowrite.main(["pull", "doc_123", "--keep-marks", "--stdout"])
                self.assertEqual(rc, 0)
                self.assertEqual(captured[-1]["query"], {"strip_marks": 0})
                self.assertIn("# 测试文档", out_buf.getvalue())
            finally:
                os.chdir(cwd_before)

    def test_headers_include_csrf_and_cli_marker_without_auth_when_anonymous(self) -> None:
        anon_headers = cowrite._request_headers(None, "application/json")
        self.assertNotIn("Authorization", anon_headers)
        self.assertEqual(anon_headers["X-Requested-With"], "cowrite")
        self.assertEqual(anon_headers["X-Cowrite-Client"], "cli")

        tok_headers = cowrite._request_headers("cw_abc", "application/json")
        self.assertEqual(tok_headers["Authorization"], "Bearer cw_abc")

    def test_pull_refuses_overwrite_without_force_and_allows_force(self) -> None:
        def fake_dl(base_url, token, path, **kwargs):
            return b"# remote new\n", "attachment; filename=\"meeting.md\""

        with tempfile.TemporaryDirectory() as tmp:
            cwd_before = os.getcwd()
            os.chdir(tmp)
            try:
                existing = Path(tmp) / "meeting.md"
                original_bytes = b"# local unsaved draft\n"
                existing.write_bytes(original_bytes)

                # Default filename conflict -> exit 1, file_exists, bytes untouched
                buf = io.StringIO()
                with (
                    mock.patch.dict(os.environ, {"HOME": tmp}, clear=True),
                    mock.patch.object(cowrite, "_api_download", side_effect=fake_dl),
                    mock.patch("sys.stdout", buf),
                ):
                    rc = cowrite.main(["--json", "pull", "doc_123"])
                self.assertEqual(rc, 1)
                self.assertEqual(json.loads(buf.getvalue())["error"], "file_exists")
                self.assertEqual(existing.read_bytes(), original_bytes)

                # Explicit -o pointing to existing file also refused without --force
                buf2 = io.StringIO()
                with (
                    mock.patch.dict(os.environ, {"HOME": tmp}, clear=True),
                    mock.patch.object(cowrite, "_api_download", side_effect=fake_dl),
                    mock.patch("sys.stdout", buf2),
                ):
                    rc2 = cowrite.main(["--json", "pull", "doc_123", "-o", str(existing)])
                self.assertEqual(rc2, 1)
                self.assertEqual(json.loads(buf2.getvalue())["error"], "file_exists")
                self.assertEqual(existing.read_bytes(), original_bytes)

                # Explicit -o to a brand-new file succeeds without --force
                fresh = Path(tmp) / "fresh.md"
                with (
                    mock.patch.dict(os.environ, {"HOME": tmp}, clear=True),
                    mock.patch.object(cowrite, "_api_download", side_effect=fake_dl),
                    mock.patch("sys.stdout", io.StringIO()),
                ):
                    rc3 = cowrite.main(["pull", "doc_123", "-o", str(fresh)])
                self.assertEqual(rc3, 0)
                self.assertEqual(fresh.read_bytes(), b"# remote new\n")

                # Explicit --force overwrites existing file atomically
                with (
                    mock.patch.dict(os.environ, {"HOME": tmp}, clear=True),
                    mock.patch.object(cowrite, "_api_download", side_effect=fake_dl),
                    mock.patch("sys.stdout", io.StringIO()),
                ):
                    rc4 = cowrite.main(["pull", "doc_123", "--force"])
                self.assertEqual(rc4, 0)
                self.assertEqual(existing.read_bytes(), b"# remote new\n")
            finally:
                os.chdir(cwd_before)

    def test_cmd_read_displays_custom_mark_instructions_and_json_passthrough(self) -> None:
        doc_payload = {
            "id": "doc_marks",
            "title": "标记文档",
            "status": "revising",
            "content_revision": 2,
            "sync_version": 3,
            "folder_path": None,
            "tags": [],
            "content_md": "红标句和黄标句与加粗句。",
            "mark_semantics": {
                "red": {"label": "红标", "instruction": "全面改写"},
                "yellow": {"label": "标黄", "instruction": "再细化"},
                "bold": {"label": "加粗", "instruction": ""},
            },
            "semantic_marks": [
                {"type": "red", "text": "红标句", "paragraph": 1, "start": 0, "end": 3, "label": "红标", "instruction": "全面改写"},
                {"type": "yellow", "text": "黄标句", "paragraph": 1, "start": 4, "end": 7},
                {"type": "bold", "text": "加粗句", "paragraph": 1, "start": 8, "end": 11, "label": "加粗", "instruction": ""},
            ],
            "annotations": [],
        }

        def fake_req(base_url, token, method, path, **kwargs):
            return doc_payload

        text_buf = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"COWRITE_TOKEN": "cw_tok", "COWRITE_BASE_URL": "http://127.0.0.1:8092"}),
            mock.patch.object(cowrite, "_api_request", side_effect=fake_req),
            mock.patch("sys.stdout", text_buf),
        ):
            rc = cowrite.main(["read", "doc_marks", "--no-body"])
        self.assertEqual(rc, 0)
        text_out = text_buf.getvalue()
        self.assertIn("#1 [红标] '红标句' -> 指令：全面改写", text_out)
        self.assertIn("#2 [标黄] '黄标句' -> 指令：再细化", text_out)
        self.assertIn("#3 [加粗] '加粗句'", text_out)
        self.assertNotIn("加粗句' -> 指令", text_out)

        json_buf = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"COWRITE_TOKEN": "cw_tok", "COWRITE_BASE_URL": "http://127.0.0.1:8092"}),
            mock.patch.object(cowrite, "_api_request", side_effect=fake_req),
            mock.patch("sys.stdout", json_buf),
        ):
            rc2 = cowrite.main(["--json", "read", "doc_marks"])
        self.assertEqual(rc2, 0)
        parsed = json.loads(json_buf.getvalue())
        self.assertEqual(parsed["mark_semantics"]["red"]["instruction"], "全面改写")
        self.assertEqual(parsed["semantic_marks"][0]["instruction"], "全面改写")

    def test_cmd_pull_final_explicit_and_no_fallback(self) -> None:
        captured: list[dict[str, object]] = []

        def fake_dl(base_url, token, path, **kwargs):
            captured.append({"url": f"{base_url}{path}", "query": kwargs.get("query")})
            return "# 定稿内容\n".encode("utf-8"), 'attachment; filename="final.md"'

        with tempfile.TemporaryDirectory() as tmp:
            cwd_before = os.getcwd()
            os.chdir(tmp)
            try:
                buf = io.StringIO()
                with (
                    mock.patch.dict(
                        os.environ,
                        {"HOME": tmp, "COWRITE_BASE_URL": "http://127.0.0.1:8092/cowrite"},
                        clear=True,
                    ),
                    mock.patch.object(cowrite, "_api_download", side_effect=fake_dl),
                    mock.patch("sys.stdout", buf),
                ):
                    rc = cowrite.main(["--json", "pull", "doc_fin", "--final", "-o", str(Path(tmp) / "out.md")])
                self.assertEqual(rc, 0)
                self.assertEqual(
                    captured[-1]["url"],
                    "http://127.0.0.1:8092/cowrite/api/docs/doc_fin/finals/latest/download",
                )
                self.assertEqual(captured[-1]["query"], {"strip_marks": 1})
                out_json = json.loads(buf.getvalue())
                self.assertTrue(out_json["final"])
                self.assertEqual((Path(tmp) / "out.md").read_text(encoding="utf-8"), "# 定稿内容\n")

                # --final --keep-marks --stdout
                out_buf = io.StringIO()
                with (
                    mock.patch.dict(os.environ, {"HOME": tmp}, clear=True),
                    mock.patch.object(cowrite, "_api_download", side_effect=fake_dl),
                    mock.patch("sys.stdout", out_buf),
                ):
                    rc2 = cowrite.main(["pull", "doc_fin", "--final", "--keep-marks", "--stdout"])
                self.assertEqual(rc2, 0)
                self.assertEqual(captured[-1]["query"], {"strip_marks": 0})
                self.assertIn("# 定稿内容", out_buf.getvalue())

                # 404 final_not_found MUST fail without falling back to /download or writing files
                calls_404: list[str] = []

                def fake_404(base_url, token, path, **kwargs):
                    calls_404.append(path)
                    raise cowrite.CowriteError("该文档尚无已定稿版本", exit_code=1, status=404, code="final_not_found")

                err_target = Path(tmp) / "must_not_exist.md"
                err_buf = io.StringIO()
                with (
                    mock.patch.dict(os.environ, {"HOME": tmp}, clear=True),
                    mock.patch.object(cowrite, "_api_download", side_effect=fake_404),
                    mock.patch("sys.stdout", err_buf),
                ):
                    rc3 = cowrite.main(["--json", "pull", "doc_draft", "--final", "-o", str(err_target)])
                self.assertEqual(rc3, 1)
                self.assertEqual(calls_404, ["/api/docs/doc_draft/finals/latest/download"])
                self.assertFalse(err_target.exists())
                err_json = json.loads(err_buf.getvalue())
                self.assertFalse(err_json["ok"])
                self.assertEqual(err_json["error"], "final_not_found")
                self.assertEqual(err_json["status"], 404)
            finally:
                os.chdir(cwd_before)

    def test_cmd_read_shows_latest_final_version(self) -> None:
        doc_payload = {
            "id": "doc_f",
            "title": "含定稿文档",
            "status": "revising",
            "content_revision": 4,
            "sync_version": 7,
            "latest_final_version": 3,
            "folder_path": None,
            "tags": [],
            "content_md": "草稿正文",
            "semantic_marks": [],
            "annotations": [],
        }

        text_buf = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"COWRITE_TOKEN": "cw_tok", "COWRITE_BASE_URL": "http://127.0.0.1:8092"}),
            mock.patch.object(cowrite, "_api_request", return_value=doc_payload),
            mock.patch("sys.stdout", text_buf),
        ):
            rc = cowrite.main(["read", "doc_f", "--no-body"])
        self.assertEqual(rc, 0)
        self.assertIn("latest_final=v3", text_buf.getvalue())

        json_buf = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"COWRITE_TOKEN": "cw_tok", "COWRITE_BASE_URL": "http://127.0.0.1:8092"}),
            mock.patch.object(cowrite, "_api_request", return_value=doc_payload),
            mock.patch("sys.stdout", json_buf),
        ):
            rc2 = cowrite.main(["--json", "read", "doc_f"])
        self.assertEqual(rc2, 0)
        self.assertEqual(json.loads(json_buf.getvalue())["latest_final_version"], 3)

    def test_cli_assets_sha256_parity(self) -> None:
        assets_dir = CLI_DIR.parent / "backend" / "app" / "cli_assets"
        for name in ("cowrite.py", "SKILL.md", "README.md"):
            cli_hash = hashlib.sha256((CLI_DIR / name).read_bytes()).hexdigest()
            asset_hash = hashlib.sha256((assets_dir / name).read_bytes()).hexdigest()
            self.assertEqual(cli_hash, asset_hash, f"{name} mismatch between cli/ and backend/app/cli_assets/")

    def test_cli_reports_release_version(self) -> None:
        self.assertEqual(cowrite.VERSION, "1.5.0")
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            with self.assertRaises(SystemExit) as ctx:
                cowrite.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertEqual(buf.getvalue().strip(), "cowrite-cli 1.5.0")


if __name__ == "__main__":
    unittest.main()

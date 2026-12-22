"""Document collaboration, clean markdown download, and CLI asset endpoints."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from app.clock import Clock
from app.config import Settings
from app.core.llm_config import resolve_llm_config
from app.db import sqlite
from app.deps import (
    ActorContext,
    CurrentUser,
    dual_actor,
    dual_actor_context,
    get_clock,
    get_db,
    get_settings,
    require_admin_web,
)
from app.docs import document, llm_client, revision_history, service, upload
from app.docs import schemas as s
from app.errors import ApiError

router = APIRouter(prefix="/api", tags=["docs"])
log = logging.getLogger("cowrite.docs")

read_actor = dual_actor("docs:read")
read_actor_ctx = dual_actor_context("docs:read")
write_actor_ctx = dual_actor_context("docs:write")

VALID_DOC_PAGE_SIZES = frozenset({20, 50})
CLI_ASSETS_DIR = Path(__file__).resolve().parent.parent / "cli_assets"


def _annotation_privacy(doc: dict, actor: ActorContext) -> dict:
    if actor.role == "bot":
        for annotation in doc.get("annotations") or ():
            for field in (
                "proposer_label",
                "proposer_kind",
                "proposed_at",
                "recorded_model",
                "recorded_model_source",
                "commenter_label",
                "has_revision_history",
            ):
                annotation.pop(field, None)
        doc.pop("processed_count", None)
    return doc


async def _background_auto_tag(settings: Settings, clock: Clock, doc_id: str, title: str, content_md: str) -> None:
    try:

        def read_context():
            conn = sqlite.connect(settings.resolved_db_path)
            try:
                return (
                    service.top_existing_tags(conn, limit=50),
                    resolve_llm_config(conn, settings),
                )
            finally:
                conn.close()

        existing_tags, llm_cfg = await asyncio.to_thread(read_context)
        if not llm_cfg.configured:
            return
        suggested = await llm_client.suggest_tags(llm_cfg, title, content_md, existing_tags)
        if not suggested:
            return

        def write_tags() -> None:
            conn = sqlite.connect(settings.resolved_db_path)
            try:
                service.apply_auto_tags(conn, doc_id, suggested, clock, mode="if_empty")
            finally:
                conn.close()

        await asyncio.to_thread(write_tags)
    except ApiError as exc:
        log.warning("auto-tag skipped for %s: %s", doc_id, exc.code)
    except Exception as exc:  # pragma: no cover
        log.warning("auto-tag failed for %s: %s", doc_id, type(exc).__name__)


def _schedule_auto_tag(
    background_tasks: BackgroundTasks,
    db: sqlite3.Connection,
    settings: Settings,
    clock: Clock,
    doc: dict,
) -> None:
    if doc.get("tags"):
        return
    if len((doc.get("content_md") or "").strip()) < 20:
        return
    if not resolve_llm_config(db, settings).configured:
        return
    background_tasks.add_task(_background_auto_tag, settings, clock, doc["id"], doc["title"], doc["content_md"])


def _cli_asset_response(filename: str, media_type: str, *, download_name: str | None = None) -> Response:
    asset = (CLI_ASSETS_DIR / filename).resolve()
    if asset.parent != CLI_ASSETS_DIR.resolve() or not asset.is_file():
        raise ApiError(404, "cli_asset_unavailable", "CLI 资产暂不可用")
    out_name = download_name or filename
    return Response(
        content=asset.read_bytes(),
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{out_name}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/cli/cowrite.py")
def download_cli_script(_: str = Depends(read_actor)) -> Response:
    return _cli_asset_response("cowrite.py", "text/x-python; charset=utf-8")


@router.get("/cli/SKILL.md")
def download_cli_skill(_: str = Depends(read_actor)) -> Response:
    return _cli_asset_response("SKILL.md", "text/markdown; charset=utf-8")


@router.get("/cli/README.md")
def download_cli_readme(_: str = Depends(read_actor)) -> Response:
    return _cli_asset_response("README.md", "text/markdown; charset=utf-8")


@router.get("/folders", response_model=s.FoldersListing)
def list_folders(_: str = Depends(read_actor), db: sqlite3.Connection = Depends(get_db)):
    return service.list_folders(db)


@router.post("/folders", status_code=201, response_model=s.FolderOut)
def create_folder(
    body: s.FolderCreate,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    clock: Clock = Depends(get_clock),
):
    return service.create_folder(db, body, clock)


@router.patch("/folders/{folder_id}", response_model=s.FolderOut)
def update_folder(
    folder_id: str,
    body: s.FolderPatch,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    clock: Clock = Depends(get_clock),
):
    return service.update_folder(db, folder_id, body, clock)


@router.delete("/folders/{folder_id}", status_code=204)
def delete_folder(
    folder_id: str,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    clock: Clock = Depends(get_clock),
) -> Response:
    service.delete_folder(db, folder_id, clock)
    return Response(status_code=204)


@router.get("/sync", response_model=s.ListSync)
def sync_list(_: str = Depends(read_actor), db: sqlite3.Connection = Depends(get_db)):
    return service.list_sync(db)


@router.get("/docs", response_model=s.Listing)
def list_docs(
    q: str = Query(default="", max_length=200),
    status: str = Query(default="", max_length=32),
    folder_id: str = Query(default="", max_length=100),
    tag: str = Query(default="", max_length=60),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20),
    _: str = Depends(read_actor),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    if page_size not in VALID_DOC_PAGE_SIZES:
        raise ApiError(422, "invalid_page_size", "每页条数仅支持 20 或 50")
    return service.listing(db, settings, page, page_size, status, q, folder_id=folder_id, tag=tag)


@router.post("/docs", status_code=201, response_model=s.Doc)
def create_doc(
    body: s.Create,
    background_tasks: BackgroundTasks,
    actor: ActorContext = Depends(write_actor_ctx),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    doc = service.create(
        db,
        body,
        "bot_push" if actor.role == "bot" else "manual",
        settings,
        clock,
        token_name=actor.token_name,
        actor=revision_history.Actor.from_context(actor),
    )
    _schedule_auto_tag(background_tasks, db, settings, clock, doc)
    return _annotation_privacy(doc, actor)


@router.post("/docs/upload", status_code=201, response_model=s.Doc)
async def upload_doc(
    request: Request,
    background_tasks: BackgroundTasks,
    user: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    name, content, meta = await upload.read_markdown(request)
    title = "" if re.search(r"^#\s+", content, re.M) else Path(name).stem[:300]
    try:
        body = s.Create(
            title=title,
            content_md=content,
            source_meta={"filename": name},
            folder_id=meta["folder_id"],
            folder_path=meta["folder_path"],
            tags=meta["tags"],
        )
    except ValidationError as exc:
        raise ApiError(422, "invalid_metadata", exc.errors()[0]["msg"]) from exc
    doc = await asyncio.to_thread(
        service.create, db, body, "upload", settings, clock, actor=revision_history.Actor.from_user(user)
    )
    _schedule_auto_tag(background_tasks, db, settings, clock, doc)
    return doc


@router.post("/docs/draft", response_model=s.Doc)
async def draft_doc(
    body: s.Draft,
    background_tasks: BackgroundTasks,
    user: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    llm_cfg = resolve_llm_config(db, settings)
    service.validate_folder_hint(db, body.folder_id, body.folder_path)
    payload = {
        "model": llm_client.model(llm_cfg, body.model),
        "max_tokens": 8192,
        "messages": [
            {"role": "system", "content": "根据需求起草 Markdown 文档，只输出正文，不输出代码围栏。"},
            {"role": "user", "content": ("标题：" + body.title + "\n" if body.title else "") + body.instruction},
        ],
    }
    content = "".join([part async for part in llm_client.generate(llm_cfg, payload)])
    if not content.strip():
        raise ApiError(503, "llm_empty", "AI 未返回正文，请重试")

    def persist() -> dict:
        conn = sqlite.connect(settings.resolved_db_path)
        try:
            create_body = s.Create(
                title=body.title,
                content_md=content,
                source_meta={"model": payload["model"]},
                folder_id=body.folder_id,
                folder_path=body.folder_path,
                tags=body.tags,
            )
            return service.create(
                conn, create_body, "ai_draft", settings, clock, actor=revision_history.Actor.from_user(user)
            )
        finally:
            conn.close()

    doc = await asyncio.to_thread(persist)
    _schedule_auto_tag(background_tasks, db, settings, clock, doc)
    return doc


@router.get("/docs/{doc_id}/sync", response_model=s.DocSync)
def sync_doc(
    doc_id: str,
    since_content_rev: int = Query(default=0, ge=0),
    since_sync_ver: int = Query(default=0, ge=0),
    actor: ActorContext = Depends(read_actor_ctx),
    db: sqlite3.Connection = Depends(get_db),
):
    result = service.doc_sync(db, doc_id, since_content_rev=since_content_rev, since_sync_ver=since_sync_ver)
    return _annotation_privacy(result, actor)


@router.get("/docs/{doc_id}", response_model=s.Doc)
def get_doc(
    doc_id: str,
    actor: ActorContext = Depends(read_actor_ctx),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    return _annotation_privacy(service.detail(db, doc_id, settings), actor)


def _markdown_download_response(
    *,
    content_md: str,
    doc_json_raw: str | None,
    title: str | None,
    fallback_id: str,
    strip_marks: int,
    final_version: int | None = None,
) -> Response:
    tree = json.loads(doc_json_raw) if doc_json_raw else None
    keep_marks = strip_marks == 0
    md_text = document.export_markdown(content_md, tree, keep=keep_marks)
    raw_title = (title or fallback_id).strip()
    safe_title = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", raw_title).strip(" .-") or fallback_id
    if not safe_title.lower().endswith(".md"):
        safe_title = f"{safe_title[:120]}.md"
    ascii_fallback = re.sub(r"[^A-Za-z0-9._-]+", "_", safe_title).strip("_") or f"{fallback_id}.md"
    if not ascii_fallback.lower().endswith(".md"):
        ascii_fallback += ".md"
    headers = {
        "Content-Disposition": f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(safe_title)}",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if final_version is not None:
        headers["X-Cowrite-Final-Version"] = str(final_version)
    return Response(
        content=md_text.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers=headers,
    )


@router.get("/docs/{doc_id}/download")
def download_doc(
    doc_id: str,
    strip_marks: int = Query(default=1, ge=0, le=1),
    _: str = Depends(read_actor),
    db: sqlite3.Connection = Depends(get_db),
) -> Response:
    row = service.get(db, doc_id)
    return _markdown_download_response(
        content_md=row["content_md"],
        doc_json_raw=row["doc_json"],
        title=row["title"],
        fallback_id=doc_id,
        strip_marks=strip_marks,
    )


@router.get("/docs/{doc_id}/finals/latest/download")
def download_latest_final(
    doc_id: str,
    strip_marks: int = Query(default=1, ge=0, le=1),
    _: str = Depends(read_actor),
    db: sqlite3.Connection = Depends(get_db),
) -> Response:
    service.get(db, doc_id)
    snap = service.get_latest_final_snapshot(db, doc_id)
    return _markdown_download_response(
        content_md=snap["content_md"],
        doc_json_raw=snap["doc_json"],
        title=snap["title"],
        fallback_id=doc_id,
        strip_marks=strip_marks,
        final_version=int(snap["version_no"]),
    )


@router.get("/docs/{doc_id}/finals/{snapshot_id}/download")
def download_final_snapshot(
    doc_id: str,
    snapshot_id: str,
    strip_marks: int = Query(default=1, ge=0, le=1),
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
) -> Response:
    service.get(db, doc_id)
    snap = service.get_final_snapshot(db, doc_id, snapshot_id)
    return _markdown_download_response(
        content_md=snap["content_md"],
        doc_json_raw=snap["doc_json"],
        title=snap["title"],
        fallback_id=doc_id,
        strip_marks=strip_marks,
        final_version=int(snap["version_no"]),
    )


@router.patch("/docs/{doc_id}", response_model=s.Doc)
def patch_doc(
    doc_id: str,
    body: s.Patch,
    user: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    return service.save(db, doc_id, body, settings, clock, actor=revision_history.Actor.from_user(user))


@router.patch("/docs/{doc_id}/meta", response_model=s.Doc)
def patch_doc_meta(
    doc_id: str,
    body: s.DocMetaPatch,
    actor: ActorContext = Depends(write_actor_ctx),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    return _annotation_privacy(service.update_meta(db, doc_id, body, settings, clock), actor)


@router.patch("/docs/{doc_id}/status", response_model=s.Doc)
def patch_doc_status(
    doc_id: str,
    body: s.DocStatusPatch,
    user: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    return service.update_status(db, doc_id, body, settings, clock, actor=revision_history.Actor.from_user(user))


@router.post("/docs/{doc_id}/auto-tag", response_model=s.AutoTagOut)
async def auto_tag_doc(
    doc_id: str,
    body: s.AutoTagRequest = Body(default_factory=s.AutoTagRequest),
    _: CurrentUser = Depends(require_admin_web),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    def read_doc_context():
        conn = sqlite.connect(settings.resolved_db_path)
        try:
            row = service.get(conn, doc_id)
            return (
                row["title"],
                row["content_md"],
                row["tags_json"],
                int(row["sync_version"]),
                int(row["content_revision"]),
                row["updated_at"],
                service.top_existing_tags(conn, limit=50),
                resolve_llm_config(conn, settings),
            )
        finally:
            conn.close()

    title, content_md, raw_tags, sync_ver, content_rev, updated_at, existing_tags, llm_cfg = await asyncio.to_thread(
        read_doc_context
    )
    suggested = await llm_client.suggest_tags(llm_cfg, title, content_md, existing_tags)
    if not suggested:
        return {
            "tags": json.loads(raw_tags or "[]"),
            "added": [],
            "sync_version": sync_ver,
            "content_revision": content_rev,
            "updated_at": updated_at,
        }

    def persist_tags() -> dict | None:
        conn = sqlite.connect(settings.resolved_db_path)
        try:
            return service.apply_auto_tags(conn, doc_id, suggested, clock, mode=body.mode)
        finally:
            conn.close()

    result = await asyncio.to_thread(persist_tags)
    if result is None:
        raise ApiError(404, "not_found", "未找到文档")
    return result


@router.delete("/docs/{doc_id}", status_code=204)
def delete_doc(
    doc_id: str,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
) -> Response:
    service.get(db, doc_id)
    db.execute("DELETE FROM docs WHERE id=?", (doc_id,))
    db.commit()
    return Response(status_code=204)


@router.post("/docs/{doc_id}/annotations", status_code=201, response_model=s.AnnotationOut)
def add_annotation(
    doc_id: str,
    body: s.Annotation,
    user: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    clock: Clock = Depends(get_clock),
):
    return service.add_annotation(db, doc_id, body, clock, actor=revision_history.Actor.from_user(user))


@router.patch("/docs/{doc_id}/annotations/{ann_id}", response_model=s.Doc)
def patch_annotation(
    doc_id: str,
    ann_id: str,
    body: s.AnnotationPatch,
    user: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    return service.change_annotation(
        db, doc_id, ann_id, body, settings, clock, actor=revision_history.Actor.from_user(user)
    )


@router.delete("/docs/{doc_id}/annotations/{ann_id}", response_model=s.Doc)
def delete_annotation(
    doc_id: str,
    ann_id: str,
    user: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    event = revision_history.Action("comment_delete", revision_history.Actor.from_user(user))
    with service.edit(db, doc_id, None, clock, bumps_content=False, history_action=event):
        ann = service.get_annotation(db, doc_id, ann_id)
        event.items.append(
            revision_history.Item(
                "comment_delete", revision_history.proposal_range(ann), ann_id, ann["proposal_event_item_id"]
            )
        )
        db.execute("DELETE FROM doc_annotations WHERE doc_id=? AND id=?", (doc_id, ann_id))
    return service.detail(db, doc_id, settings)


@router.post("/docs/{doc_id}/annotations/batch", response_model=s.Doc)
def batch_annotations(
    doc_id: str,
    body: s.Batch,
    user: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    return service.batch_annotations(db, doc_id, body, settings, clock, actor=revision_history.Actor.from_user(user))


@router.post("/docs/{doc_id}/proposals", status_code=201, response_model=s.Doc)
def proposals(
    doc_id: str,
    body: s.Proposals,
    actor: ActorContext = Depends(write_actor_ctx),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    raw_model = (body.model or "").strip()
    clean_token_name = service.normalize_source_name(actor.token_name)
    if clean_token_name and raw_model.lower() in {"", "agent", "agent-cli"}:
        proposal_model = clean_token_name
    else:
        proposal_model = raw_model or "agent"
    result = service.store_proposals(
        db,
        doc_id,
        body.revision,
        body.proposals,
        proposal_model,
        settings,
        clock,
        content_revision=body.content_revision,
        actor=revision_history.Actor.from_context(actor),
        history_model=service.normalize_source_name(raw_model)
        if raw_model.lower() not in {"agent", "agent-cli"}
        else None,
    )
    return _annotation_privacy(result, actor)


def _sse_event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _parse_revision_line(
    line: str,
    mode: str,
    allowed_ids: set[str],
    seen_ids: set[str],
) -> tuple[s.Proposal | None, dict | None]:
    clean = line.strip()
    if not clean or clean.startswith("```") or not clean.startswith("{"):
        return None, None
    try:
        data = json.loads(clean)
    except ValueError:
        return None, {"code": "invalid_proposal_payload", "message": "模型返回了无法解析的提案 JSON"}
    if not isinstance(data, dict):
        return None, {"code": "invalid_proposal_payload", "message": "模型返回的提案须为 JSON 对象"}
    raw_note = data.get("note", "")
    if raw_note is None:
        raw_note = ""
    if not isinstance(raw_note, str):
        return None, {"code": "invalid_proposal_payload", "message": "模型返回的 note 字段须为字符串"}
    raw_text = data.get("text")
    if "text" not in data or not isinstance(raw_text, str):
        err: dict = {
            "code": "missing_proposal_text",
            "message": "模型输出缺少有效的字符串 text 字段，已拒绝该条提案",
        }
        if isinstance(data.get("annotation_id"), str) and data["annotation_id"]:
            err["annotation_id"] = data["annotation_id"]
        return None, err
    if mode == "full_doc":
        if "__full_doc__" in seen_ids:
            return None, {"code": "duplicate_proposal", "message": "模型重复输出了全文提案，已忽略重复项"}
        try:
            prop = s.Proposal(mode="full_doc", text=raw_text, note=raw_note)
        except ValidationError:
            return None, {"code": "invalid_proposal_payload", "message": "模型返回的全文提案不符合格式限制"}
        seen_ids.add("__full_doc__")
        return prop, None
    raw_ann_id = data.get("annotation_id")
    if not isinstance(raw_ann_id, str) or not raw_ann_id.strip():
        return None, {"code": "invalid_proposal_payload", "message": "模型输出缺少有效的 annotation_id"}
    ann_id = raw_ann_id.strip()
    if ann_id not in allowed_ids:
        return None, {
            "code": "unexpected_annotation_id",
            "annotation_id": ann_id,
            "message": f"模型返回了不在本次修订范围内的批注 ID：{ann_id}",
        }
    if ann_id in seen_ids:
        return None, {
            "code": "duplicate_proposal",
            "annotation_id": ann_id,
            "message": f"模型重复输出了同一批注的提案，已忽略重复项：{ann_id}",
        }
    try:
        prop = s.Proposal(annotation_id=ann_id, text=raw_text, note=raw_note)
    except ValidationError:
        return None, {
            "code": "invalid_proposal_payload",
            "annotation_id": ann_id,
            "message": "模型返回的提案不符合格式限制",
        }
    seen_ids.add(ann_id)
    return prop, None


@router.post("/docs/{doc_id}/revise")
def revise(
    doc_id: str,
    body: s.Revise,
    user: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    llm_cfg = resolve_llm_config(db, settings)
    doc = service.detail(db, doc_id, settings)
    expected_rev = body.content_revision if body.content_revision is not None else body.revision
    if doc["content_revision"] != expected_rev:
        raise ApiError(
            409,
            "revision_conflict",
            "文档已改变，请先重新载入",
            extra={
                "revision": doc["revision"],
                "content_revision": doc["content_revision"],
                "sync_version": doc["sync_version"],
            },
        )
    by_id = {a["id"]: a for a in doc["annotations"]}
    annotations = [
        by_id[i]
        for i in dict.fromkeys(body.annotation_ids)
        if i in by_id
        and by_id[i]["kind"] != "full_doc"
        and by_id[i]["anchor_valid"]
        and by_id[i]["status"] in {"open", "proposed"}
        and by_id[i]["instruction"].strip()
    ]
    if body.mode == "annotations" and not annotations:
        raise ApiError(422, "no_annotations", "请选择有指令且位置有效的批注")
    if body.mode == "full_doc" and not body.global_instruction.strip():
        raise ApiError(422, "instruction_required", "请填写全文修订要求")
    if not llm_cfg.configured:
        raise ApiError(503, "llm_unconfigured", "AI 模型尚未配置，请前往「设置 → AI 模型配置」填写或使用外部 Agent CLI")
    model_name = llm_client.model(llm_cfg, body.model)
    payload = llm_client.revision_payload(llm_cfg, doc, annotations, body, mark_semantics=doc["mark_semantics"])

    allowed_ids = {a["id"] for a in annotations}

    async def stream():
        yield _sse_event("start", {"model": model_name, "revision": doc["revision"]})
        saved = 0
        item_errors: list[dict] = []
        seen_ids: set[str] = set()
        try:
            raw_buffer = ""

            def flush_items(items: list[s.Proposal]) -> list[dict]:
                nonlocal saved
                if not items:
                    return []
                conn = sqlite.connect(settings.resolved_db_path)
                try:
                    persisted_ids: list[str] = []
                    updated_doc = service.store_proposals(
                        conn,
                        doc_id,
                        doc["revision"],
                        items,
                        model_name,
                        settings,
                        clock,
                        content_revision=doc["content_revision"],
                        created_ids_out=persisted_ids,
                        actor=revision_history.Actor.from_user(user),
                        model_source="server",
                        history_model=model_name,
                        expected_versions={a["id"]: a["version"] for a in annotations},
                    )
                    saved += len(items)
                    ann_by_id = {ann["id"]: ann for ann in updated_doc["annotations"]}
                    return [ann_by_id[aid] for aid in persisted_ids if aid in ann_by_id]
                finally:
                    conn.close()

            async for chunk in llm_client.generate(llm_cfg, payload):
                raw_buffer += chunk
                while "\n" in raw_buffer:
                    line, raw_buffer = raw_buffer.split("\n", 1)
                    item, err = _parse_revision_line(line, body.mode, allowed_ids, seen_ids)
                    if err is not None:
                        item_errors.append(err)
                        yield _sse_event("proposal_error", err)
                        continue
                    if item is not None:
                        persisted = await asyncio.to_thread(flush_items, [item])
                        event_payload: dict = {
                            "annotation_id": item.annotation_id,
                            "text": item.text,
                            "note": item.note,
                            "model": model_name,
                        }
                        if body.mode == "full_doc":
                            event_payload["mode"] = "full_doc"
                        if persisted:
                            event_payload["annotation"] = persisted[0]
                            event_payload["annotation_id"] = persisted[0]["id"]
                        yield _sse_event("proposal", event_payload)
            if raw_buffer.strip():
                item, err = _parse_revision_line(raw_buffer, body.mode, allowed_ids, seen_ids)
                if err is not None:
                    item_errors.append(err)
                    yield _sse_event("proposal_error", err)
                elif item is not None:
                    persisted = await asyncio.to_thread(flush_items, [item])
                    event_payload = {
                        "annotation_id": item.annotation_id,
                        "text": item.text,
                        "note": item.note,
                        "model": model_name,
                    }
                    if body.mode == "full_doc":
                        event_payload["mode"] = "full_doc"
                    if persisted:
                        event_payload["annotation"] = persisted[0]
                        event_payload["annotation_id"] = persisted[0]["id"]
                    yield _sse_event("proposal", event_payload)
            if not saved:
                err_msg = item_errors[0]["message"] if item_errors else "AI 未生成有效提案，请重试"
                yield _sse_event(
                    "error",
                    {
                        "code": "llm_empty",
                        "error": "llm_empty",
                        "status": 503,
                        "message": err_msg,
                        "details": item_errors,
                    },
                )
                return
            yield _sse_event("done", {"saved": saved, "model": model_name, "error_count": len(item_errors)})
        except ApiError as exc:
            err_payload: dict = {
                "code": exc.code,
                "error": exc.code,
                "status": exc.status,
                "message": exc.message,
            }
            if exc.extra:
                err_payload.update(exc.extra)
            yield _sse_event("error", err_payload)
        except Exception as exc:  # pragma: no cover
            log.warning("revise stream failed for %s: %s", doc_id, type(exc).__name__)
            yield _sse_event(
                "error",
                {
                    "code": "llm_unavailable",
                    "error": "llm_unavailable",
                    "status": 503,
                    "message": "修订流中断，已收到的提案已保存",
                },
            )

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/docs/{doc_id}/snapshots", response_model=s.Snapshots)
def snapshots(
    doc_id: str,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
):
    service.get(db, doc_id)
    items = []
    for row in db.execute("SELECT * FROM doc_snapshots WHERE doc_id=? ORDER BY version_no DESC", (doc_id,)):
        item = dict(row)
        item["doc_json"] = json.loads(item["doc_json"]) if item["doc_json"] else None
        meta_raw = item.pop("meta_json", None)
        item.pop("base_content_md", None)
        meta = json.loads(meta_raw) if meta_raw else {}
        item["summary"] = meta.get("summary", "") if isinstance(meta, dict) else ""
        items.append(item)
    return {"items": items}


@router.get("/docs/{doc_id}/revision-events")
def revision_events(
    doc_id: str,
    before: int | None = Query(None, ge=1),
    limit: int = Query(30, ge=1, le=100),
    action: str = Query("", max_length=100),
    actor: str = Query("", max_length=120),
    since: str | None = Query(None, max_length=32),
    until: str | None = Query(None, max_length=32),
    q: str = Query("", max_length=200),
    annotation_id: str = Query("", max_length=100),
    processed: bool = False,
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
):
    service.get(db, doc_id)
    return revision_history.list_events(
        db, doc_id, before, limit, action, actor, since, until, q, annotation_id, processed
    )


@router.get("/docs/{doc_id}/revision-events/{event_id}")
def revision_event(
    doc_id: str,
    event_id: int,
    after: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=50),
    _: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
):
    return revision_history.get_event(db, doc_id, event_id, after, limit)


@router.post("/docs/{doc_id}/snapshots", status_code=201, response_model=s.Doc)
def save_snapshot(
    doc_id: str,
    body: s.Version,
    user: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    event = revision_history.Action("snapshot", revision_history.Actor.from_user(user))
    with service.edit(
        db,
        doc_id,
        body.revision,
        clock,
        content_revision=body.content_revision,
        bumps_content=False,
        history_action=event,
    ) as r:
        event.snapshot_id = service.snapshot(db, r, "manual", clock, meta={"summary": "手动保存快照"})
    return service.detail(db, doc_id, settings)


@router.post("/docs/{doc_id}/snapshots/{snap_id}/restore", response_model=s.Doc)
def restore_snapshot(
    doc_id: str,
    snap_id: str,
    body: s.RestoreSnapshot,
    user: CurrentUser = Depends(require_admin_web),
    db: sqlite3.Connection = Depends(get_db),
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
):
    return service.restore_snapshot(
        db, doc_id, snap_id, body, settings, clock, actor=revision_history.Actor.from_user(user)
    )

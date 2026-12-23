"""Transactional document operations. This module only receives app.db connections."""

import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from hashlib import sha256
from typing import Literal
from uuid import uuid4

from app.core.mark_semantics import resolve_mark_semantics_map
from app.docs import document, markdown_json, references
from app.docs import revision_history as history
from app.docs.schemas import (
    MAX_TAGS,
    Annotation,
    AnnotationPatch,
    Batch,
    Create,
    DocMetaPatch,
    DocStatusPatch,
    FolderCreate,
    FolderPatch,
    Patch,
    Proposal,
    RestoreSnapshot,
    normalize_folder_name,
    normalize_tags,
    parse_folder_path,
)
from app.errors import ApiError, not_found

MARK_LABELS = {
    "red": "标红",
    "yellow": "标黄",
    "green": "标绿",
    "bold": "加粗",
    "italic": "斜体",
    "underline": "下划线",
    "wavyUnderline": "波浪线",
    "strike": "删除线",
}


def uid(prefix: str) -> str:
    return prefix + uuid4().hex


def _parse_tags_json(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    return [item for item in parsed if isinstance(item, str)] if isinstance(parsed, list) else []


def _folder_rows(db: sqlite3.Connection) -> list[sqlite3.Row]:
    return db.execute("SELECT * FROM doc_folders").fetchall()


def _folder_map(db: sqlite3.Connection) -> dict[str, dict]:
    rows = _folder_rows(db)
    by_id = {row["id"]: dict(row) for row in rows}
    for folder in by_id.values():
        parent_id = folder["parent_id"]
        if parent_id and parent_id in by_id:
            folder["path"] = f"{by_id[parent_id]['name']}/{folder['name']}"
        else:
            folder["path"] = folder["name"]
    return by_id


def _folder_out_list(db: sqlite3.Connection) -> tuple[list[dict], int, int]:
    folders = _folder_map(db)
    direct_counts: dict[str, int] = {}
    unfiled_count = 0
    total_count = 0
    for row in db.execute("SELECT folder_id, COUNT(*) AS n FROM docs GROUP BY folder_id"):
        count = int(row["n"])
        total_count += count
        fid = row["folder_id"]
        if fid is None:
            unfiled_count += count
        else:
            direct_counts[fid] = count

    children_by_parent: dict[str | None, list[dict]] = {}
    for folder in folders.values():
        children_by_parent.setdefault(folder["parent_id"], []).append(folder)

    def sort_key(item: dict) -> tuple[str, str, str]:
        return (item["name"].casefold(), item["created_at"], item["id"])

    ordered: list[dict] = []
    for root in sorted(children_by_parent.get(None, []), key=sort_key):
        children = sorted(children_by_parent.get(root["id"], []), key=sort_key)
        child_total = sum(direct_counts.get(child["id"], 0) for child in children)
        ordered.append(
            {
                "id": root["id"],
                "name": root["name"],
                "parent_id": None,
                "path": root["path"],
                "doc_count": direct_counts.get(root["id"], 0) + child_total,
                "created_at": root["created_at"],
                "updated_at": root["updated_at"],
            }
        )
        for child in children:
            ordered.append(
                {
                    "id": child["id"],
                    "name": child["name"],
                    "parent_id": child["parent_id"],
                    "path": child["path"],
                    "doc_count": direct_counts.get(child["id"], 0),
                    "created_at": child["created_at"],
                    "updated_at": child["updated_at"],
                }
            )
    return ordered, unfiled_count, total_count


def list_folders(db: sqlite3.Connection) -> dict:
    items, unfiled_count, total_count = _folder_out_list(db)
    return {"items": items, "unfiled_count": unfiled_count, "total_count": total_count}


def _find_sibling_folder(
    db: sqlite3.Connection, parent_id: str | None, name: str, exclude_id: str | None = None
) -> sqlite3.Row | None:
    target = name.casefold()
    if parent_id is None:
        rows = db.execute("SELECT * FROM doc_folders WHERE parent_id IS NULL").fetchall()
    else:
        rows = db.execute("SELECT * FROM doc_folders WHERE parent_id=?", (parent_id,)).fetchall()
    for row in rows:
        if exclude_id and row["id"] == exclude_id:
            continue
        if row["name"].casefold() == target:
            return row
    return None


def _ensure_folder_path_in_tx(db: sqlite3.Connection, raw_path: str, clock) -> str:
    try:
        parts = parse_folder_path(raw_path)
    except ValueError as exc:
        raise ApiError(422, "invalid_folder", str(exc)) from exc
    parent_id: str | None = None
    now = clock.now_iso()
    for part in parts:
        existing = _find_sibling_folder(db, parent_id, part)
        if existing is not None:
            parent_id = existing["id"]
            continue
        folder_id = uid("fld_")
        db.execute(
            "INSERT INTO doc_folders(id,name,parent_id,created_at,updated_at) VALUES(?,?,?,?,?)",
            (folder_id, part, parent_id, now, now),
        )
        parent_id = folder_id
    return str(parent_id)


def _find_folder_by_path(db: sqlite3.Connection, raw_path: str) -> str:
    try:
        parts = parse_folder_path(raw_path)
    except ValueError as exc:
        raise ApiError(422, "invalid_folder", str(exc)) from exc
    normalized = "/".join(parts)
    parent_id: str | None = None
    for part in parts:
        existing = _find_sibling_folder(db, parent_id, part)
        if existing is None:
            raise ApiError(
                400,
                "folder_not_found",
                f"文件夹不存在：'{normalized}'。仅支持归入已有文件夹，请先查看已有文件夹列表或留空进入未归档；"
                "新文件夹由管理员在网页端创建",
            )
        parent_id = existing["id"]
    return str(parent_id)


def resolve_folder_input_in_tx(
    db: sqlite3.Connection, folder_id: str | None, folder_path: str | None, clock
) -> str | None:
    del clock
    clean_id = (folder_id or "").strip()
    clean_path = (folder_path or "").strip()
    if clean_id and clean_path:
        raise ApiError(422, "invalid_folder", "folder_id 与 folder_path 不能同时指定")
    if clean_path:
        return _find_folder_by_path(db, clean_path)
    if clean_id:
        row = db.execute("SELECT id FROM doc_folders WHERE id=?", (clean_id,)).fetchone()
        if row is None:
            raise not_found()
        return clean_id
    return None


def validate_folder_hint(db: sqlite3.Connection, folder_id: str | None, folder_path: str | None) -> None:
    clean_id = (folder_id or "").strip()
    clean_path = (folder_path or "").strip()
    if clean_id and clean_path:
        raise ApiError(422, "invalid_folder", "folder_id 与 folder_path 不能同时指定")
    if clean_path:
        _find_folder_by_path(db, clean_path)
    if clean_id:
        row = db.execute("SELECT id FROM doc_folders WHERE id=?", (clean_id,)).fetchone()
        if row is None:
            raise not_found()


def _folder_out_by_id(db: sqlite3.Connection, folder_id: str) -> dict:
    items, _, _ = _folder_out_list(db)
    return next(item for item in items if item["id"] == folder_id)


def create_folder(db: sqlite3.Connection, body: FolderCreate, clock) -> dict:
    has_path = body.path is not None and bool(body.path.strip())
    has_name = body.name is not None and bool(body.name.strip())
    if has_path == has_name:
        raise ApiError(422, "invalid_folder", "请传入 path 或 name（二选一）")
    db.execute("BEGIN IMMEDIATE")
    try:
        if has_path:
            folder_id = _ensure_folder_path_in_tx(db, body.path or "", clock)
        else:
            try:
                name = normalize_folder_name(body.name or "")
            except ValueError as exc:
                raise ApiError(422, "invalid_folder", str(exc)) from exc
            parent_id = (body.parent_id or "").strip() or None
            if parent_id is not None:
                parent = db.execute("SELECT id, parent_id FROM doc_folders WHERE id=?", (parent_id,)).fetchone()
                if parent is None:
                    raise not_found()
                if parent["parent_id"] is not None:
                    raise ApiError(422, "folder_depth_exceeded", "文件夹最多支持 2 级")
            if _find_sibling_folder(db, parent_id, name) is not None:
                raise ApiError(409, "folder_exists", "同级目录下已存在同名文件夹")
            folder_id, now = uid("fld_"), clock.now_iso()
            db.execute(
                "INSERT INTO doc_folders(id,name,parent_id,created_at,updated_at) VALUES(?,?,?,?,?)",
                (folder_id, name, parent_id, now, now),
            )
        db.commit()
    except sqlite3.IntegrityError as exc:
        db.rollback()
        raise ApiError(409, "folder_exists", "同级目录下已存在同名文件夹") from exc
    except BaseException:
        db.rollback()
        raise
    return _folder_out_by_id(db, folder_id)


def update_folder(db: sqlite3.Connection, folder_id: str, body: FolderPatch, clock) -> dict:
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute("SELECT * FROM doc_folders WHERE id=?", (folder_id,)).fetchone()
        if row is None:
            raise not_found()
        if "name" in body.model_fields_set and body.name is not None:
            try:
                new_name = normalize_folder_name(body.name)
            except ValueError as exc:
                raise ApiError(422, "invalid_folder", str(exc)) from exc
        else:
            new_name = row["name"]
        if "parent_id" in body.model_fields_set:
            new_parent = (body.parent_id or "").strip() or None
        else:
            new_parent = row["parent_id"]
        if new_parent == folder_id:
            raise ApiError(422, "invalid_folder", "不能将文件夹设为自身的子目录")
        if new_parent is not None:
            parent = db.execute("SELECT id, parent_id FROM doc_folders WHERE id=?", (new_parent,)).fetchone()
            if parent is None:
                raise not_found()
            if parent["parent_id"] is not None:
                raise ApiError(422, "folder_depth_exceeded", "文件夹最多支持 2 级")
            has_children = db.execute("SELECT 1 FROM doc_folders WHERE parent_id=? LIMIT 1", (folder_id,)).fetchone()
            if has_children is not None:
                raise ApiError(422, "folder_depth_exceeded", "含子文件夹的一级目录不能移入其他目录")
        if _find_sibling_folder(db, new_parent, new_name, exclude_id=folder_id) is not None:
            raise ApiError(409, "folder_exists", "同级目录下已存在同名文件夹")
        now = clock.now_iso()
        db.execute(
            "UPDATE doc_folders SET name=?, parent_id=?, updated_at=? WHERE id=?",
            (new_name, new_parent, now, folder_id),
        )
        if new_name != row["name"] or new_parent != row["parent_id"]:
            child_ids = [
                child["id"]
                for child in db.execute("SELECT id FROM doc_folders WHERE parent_id=?", (folder_id,)).fetchall()
            ]
            all_ids = [folder_id, *child_ids]
            placeholders = ",".join("?" for _ in all_ids)
            db.execute(
                f"UPDATE docs SET sync_version=sync_version+1 WHERE folder_id IN ({placeholders})",
                all_ids,
            )
        db.commit()
    except sqlite3.IntegrityError as exc:
        db.rollback()
        raise ApiError(409, "folder_exists", "同级目录下已存在同名文件夹") from exc
    except BaseException:
        db.rollback()
        raise
    return _folder_out_by_id(db, folder_id)


def delete_folder(db: sqlite3.Connection, folder_id: str, clock=None) -> None:
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute("SELECT id FROM doc_folders WHERE id=?", (folder_id,)).fetchone()
        if row is None:
            raise not_found()
        child_ids = [
            child["id"] for child in db.execute("SELECT id FROM doc_folders WHERE parent_id=?", (folder_id,)).fetchall()
        ]
        all_ids = [folder_id, *child_ids]
        placeholders = ",".join("?" for _ in all_ids)
        if clock is not None:
            db.execute(
                f"UPDATE docs SET folder_id=NULL, sync_version=sync_version+1, updated_at=?"
                f" WHERE folder_id IN ({placeholders})",
                [clock.now_iso(), *all_ids],
            )
        else:
            db.execute(
                f"UPDATE docs SET folder_id=NULL, sync_version=sync_version+1 WHERE folder_id IN ({placeholders})",
                all_ids,
            )
        db.execute("DELETE FROM doc_folders WHERE parent_id=?", (folder_id,))
        db.execute("DELETE FROM doc_folders WHERE id=?", (folder_id,))
        db.commit()
    except BaseException:
        db.rollback()
        raise


def get(db: sqlite3.Connection, doc_id: str):
    row = db.execute("SELECT * FROM docs WHERE id=?", (doc_id,)).fetchone()
    if row is None:
        raise not_found()
    return row


def _pending_counts(db: sqlite3.Connection, doc_id: str) -> tuple[int, int, int]:
    row = db.execute(
        "SELECT"
        " COUNT(*) AS pending_count,"
        " COALESCE(SUM(CASE WHEN status='open' THEN 1 ELSE 0 END), 0) AS open_count,"
        " COALESCE(SUM(CASE WHEN status='proposed' THEN 1 ELSE 0 END), 0) AS proposed_count"
        " FROM doc_annotations WHERE doc_id=? AND status IN ('open','proposed')"
        " AND (kind<>'full_doc' OR status='proposed')",
        (doc_id,),
    ).fetchone()
    return int(row["pending_count"]), int(row["open_count"]), int(row["proposed_count"])


def _parse_doc_json(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _latest_final_snapshot(db: sqlite3.Connection, doc_id: str) -> sqlite3.Row | None:
    return db.execute(
        "SELECT * FROM doc_snapshots WHERE doc_id=? AND trigger='finalized' ORDER BY version_no DESC LIMIT 1",
        (doc_id,),
    ).fetchone()


def get_latest_final_snapshot(db: sqlite3.Connection, doc_id: str) -> sqlite3.Row:
    row = _latest_final_snapshot(db, doc_id)
    if row is None:
        raise ApiError(404, "final_not_found", "该文档尚无已定稿版本")
    return row


def get_final_snapshot(db: sqlite3.Connection, doc_id: str, snap_id: str) -> sqlite3.Row:
    row = db.execute(
        "SELECT * FROM doc_snapshots WHERE doc_id=? AND id=? AND trigger='finalized'",
        (doc_id, snap_id),
    ).fetchone()
    if row is None:
        raise ApiError(404, "final_not_found", "指定的定稿版本不存在")
    return row


def _latest_final_version(db: sqlite3.Connection, doc_id: str) -> int | None:
    row = db.execute(
        "SELECT MAX(version_no) FROM doc_snapshots WHERE doc_id=? AND trigger='finalized'",
        (doc_id,),
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def _latest_final_versions_map(db: sqlite3.Connection, doc_ids: list[str]) -> dict[str, int]:
    if not doc_ids:
        return {}
    placeholders = ",".join("?" for _ in doc_ids)
    rows = db.execute(
        f"SELECT doc_id, MAX(version_no) AS latest_ver FROM doc_snapshots"
        f" WHERE trigger='finalized' AND doc_id IN ({placeholders}) GROUP BY doc_id",
        doc_ids,
    ).fetchall()
    return {str(r["doc_id"]): int(r["latest_ver"]) for r in rows if r["latest_ver"] is not None}


def _snapshot_matches_doc(snap: sqlite3.Row | None, title: str, content_md: str, doc_json_raw: str | None) -> bool:
    if snap is None:
        return False
    return (
        snap["title"] == title
        and snap["content_md"] == content_md
        and _parse_doc_json(snap["doc_json"]) == _parse_doc_json(doc_json_raw)
    )


def _version_conflict_extra(db: sqlite3.Connection, row: sqlite3.Row) -> dict:
    pending_count, open_count, proposed_count = _pending_counts(db, row["id"])
    return {
        "revision": int(row["revision"]),
        "content_revision": int(row["content_revision"]),
        "sync_version": int(row["sync_version"]),
        "status": row["status"],
        "pending_count": pending_count,
        "open_count": open_count,
        "proposed_count": proposed_count,
        "latest_final_version": _latest_final_version(db, row["id"]),
    }


def _check_sync_version(db: sqlite3.Connection, row: sqlite3.Row, expected_sync_ver: int | None) -> None:
    if expected_sync_ver is not None and expected_sync_ver != int(row["sync_version"]):
        raise ApiError(
            409,
            "sync_conflict",
            "文档状态或待处理项已变化，请刷新核对后再操作",
            extra=_version_conflict_extra(db, row),
        )


def _check_finalize_guard(
    db: sqlite3.Connection,
    row: sqlite3.Row,
    *,
    expected_content_rev: int | None,
    expected_sync_ver: int | None,
    confirm_pending: bool,
) -> int:
    if confirm_pending and (expected_content_rev is None or expected_sync_ver is None):
        raise ApiError(
            422,
            "version_required",
            "确认保留待处理项定稿时须同时提供 content_revision 与 sync_version",
            extra=_version_conflict_extra(db, row),
        )
    pending_count, _, _ = _pending_counts(db, row["id"])
    if pending_count > 0 and not confirm_pending:
        raise ApiError(
            409,
            "pending_review_items",
            f"当前仍有 {pending_count} 条未处理批注或待验收建议，请返回处理或明确确认按当前正文定稿",
            extra=_version_conflict_extra(db, row),
        )
    return pending_count


def _archive_final_snapshot_if_needed(
    db: sqlite3.Connection,
    fresh_row: sqlite3.Row,
    clock,
    *,
    pending_count: int,
) -> tuple[str | None, bool]:
    # Reopening a finalized document must not revive earlier handoff permissions.
    # Keep its original revision for evidence and allow already claimed returns
    # to be stored for comparison.
    db.execute(
        "UPDATE handoffs SET guard_revision=0 WHERE doc_id=? AND guard_revision<>0"
        " AND (state IN ('preview','waiting','claimed') OR (state='returned' AND EXISTS"
        " (SELECT 1 FROM handoff_results r WHERE r.handoff_id=handoffs.id AND r.decision IS NULL)))",
        (fresh_row["id"],),
    )
    latest = _latest_final_snapshot(db, fresh_row["id"])
    if _snapshot_matches_doc(latest, fresh_row["title"], fresh_row["content_md"], fresh_row["doc_json"]):
        return str(latest["id"]) if latest is not None else None, False
    meta: dict = {"summary": "确认定稿"}
    if pending_count > 0:
        meta["confirmed_pending_count"] = pending_count
    snap_id = snapshot(db, fresh_row, "finalized", clock, meta=meta)
    return snap_id, True


def summary(
    db,
    row,
    settings,
    folder_paths: dict[str, str] | None = None,
    latest_final_versions: dict[str, int] | None = None,
) -> dict:
    item = dict(row)
    item["source_meta"] = json.loads(item.pop("source_meta_json"))
    item["tags"] = _parse_tags_json(item.pop("tags_json", "[]"))
    fid = item.get("folder_id")
    if fid:
        paths = folder_paths if folder_paths is not None else {k: v["path"] for k, v in _folder_map(db).items()}
        item["folder_path"] = paths.get(fid)
    else:
        item["folder_id"] = None
        item["folder_path"] = None
    item.pop("content_md", None)
    item.pop("base_content_md", None)
    item.pop("doc_json", None)
    item["review_url"] = settings.review_url(row["id"])
    item["pending_count"] = _pending_counts(db, row["id"])[0]
    if latest_final_versions is not None:
        item["latest_final_version"] = latest_final_versions.get(row["id"])
    else:
        item["latest_final_version"] = _latest_final_version(db, row["id"])
    return item


def annotation_out(row) -> dict:
    item = dict(row)
    item["start"] = item.pop("start_pos")
    item["end"] = item.pop("end_pos")
    item["anchor_valid"] = bool(item["anchor_valid"])
    item.pop("proposal_revision", None)
    # Read compatibility for full proposals rejected by the earlier MVP.
    if item["kind"] == "full_doc" and item["status"] == "open" and item["proposal_text"] is None:
        item["status"] = "rejected"
    return item


def _annotations_with_history(db, doc_id):
    return [
        annotation_out(row)
        for row in db.execute(
            "SELECT a.*,pe.actor_label AS proposer_label,pe.actor_kind AS proposer_kind,"
            " pe.model AS recorded_model,pe.model_source AS recorded_model_source,"
            " pe.created_at AS proposed_at,"
            " EXISTS(SELECT 1 FROM doc_revision_items i JOIN doc_revision_events e ON i.event_id=e.id"
            "   WHERE i.annotation_id=a.id AND e.doc_id=a.doc_id) AS has_revision_history,"
            " (SELECT e.actor_label FROM doc_revision_items i JOIN doc_revision_events e ON e.id=i.event_id"
            "  WHERE i.annotation_id=a.id AND e.doc_id=a.doc_id AND i.action IN ('comment','comment_edit')"
            "  ORDER BY i.id DESC LIMIT 1) AS commenter_label"
            " FROM doc_annotations a"
            " LEFT JOIN doc_revision_items p ON p.id=a.proposal_event_item_id"
            " LEFT JOIN doc_revision_events pe ON pe.id=p.event_id AND pe.doc_id=a.doc_id"
            " WHERE a.doc_id=? ORDER BY a.created_at,a.id",
            (doc_id,),
        )
    ]


def detail(db, doc_id: str, settings, *, undo_snapshot_id: str | None = None) -> dict:
    row = get(db, doc_id)
    tree = json.loads(row["doc_json"]) if row["doc_json"] else None
    semantics_map = resolve_mark_semantics_map(db)
    enriched_marks = []
    for mark in document.semantic_marks(tree, row["content_md"]):
        spec = semantics_map.get(mark["type"], {})
        enriched_marks.append(
            {
                **mark,
                "label": spec.get("label", MARK_LABELS.get(mark["type"], mark["type"])),
                "instruction": spec.get("instruction", ""),
            }
        )
    return {
        **summary(db, row, settings),
        "content_md": row["content_md"],
        "base_content_md": row["base_content_md"],
        "doc_json": tree,
        "manual_diffs": document.manual_diffs(row["base_content_md"], row["content_md"]),
        "semantic_marks": enriched_marks,
        "mark_semantics": semantics_map,
        "annotations": _annotations_with_history(db, doc_id),
        "processed_count": history.processed_count(db, doc_id),
        "organization_suggestion": organization_suggestion(db, row),
        "reference_source_count": db.execute(
            "SELECT count(*) FROM doc_reference_sources WHERE draft_id=?", (doc_id,)
        ).fetchone()[0],
        "snapshot_count": db.execute("SELECT COUNT(*) FROM doc_snapshots WHERE doc_id=?", (doc_id,)).fetchone()[0],
        "undo_snapshot_id": undo_snapshot_id,
    }


def organization_suggestion(db, row):
    suggestion = db.execute(
        "SELECT tags_json,folder_id FROM doc_organization_suggestions WHERE doc_id=? AND content_revision=?",
        (row["id"], row["content_revision"]),
    ).fetchone()
    if suggestion is None:
        return None
    folder_id = suggestion["folder_id"]
    return {
        "tags": _parse_tags_json(suggestion["tags_json"]),
        "folder_id": folder_id,
        "folder_path": _folder_map(db).get(folder_id, {}).get("path") if folder_id else None,
    }


def doc_sync(db: sqlite3.Connection, doc_id: str, since_content_rev: int = 0, since_sync_ver: int = 0) -> dict:
    row = db.execute(
        "SELECT id, title, status, revision, content_revision, sync_version,"
        " folder_id, tags_json, updated_at"
        " FROM docs WHERE id=?",
        (doc_id,),
    ).fetchone()
    if row is None:
        raise not_found()
    content_rev = int(row["content_revision"])
    sync_ver = int(row["sync_version"])
    content_changed = content_rev != since_content_rev
    meta_changed = sync_ver != since_sync_ver
    changed = content_changed or meta_changed
    out: dict = {
        "changed": changed,
        "content_changed": content_changed,
        "meta_changed": meta_changed,
        "revision": int(row["revision"]),
        "content_revision": content_rev,
        "sync_version": sync_ver,
        "updated_at": row["updated_at"],
    }
    if not changed:
        return out
    if meta_changed:
        fid = row["folder_id"]
        folder_path = _folder_map(db).get(fid, {}).get("path") if fid else None
        annotations = _annotations_with_history(db, doc_id)
        pending_count = sum(
            1
            for ann in annotations
            if ann["status"] in {"open", "proposed"} and (ann["kind"] != "full_doc" or ann["status"] == "proposed")
        )
        snapshot_count = int(db.execute("SELECT COUNT(*) FROM doc_snapshots WHERE doc_id=?", (doc_id,)).fetchone()[0])
        out.update(
            {
                "title": row["title"],
                "status": row["status"],
                "folder_id": fid,
                "folder_path": folder_path,
                "tags": _parse_tags_json(row["tags_json"]),
                "pending_count": pending_count,
                "processed_count": history.processed_count(db, doc_id),
                "snapshot_count": snapshot_count,
                "latest_final_version": _latest_final_version(db, doc_id),
                "annotations": annotations,
            }
        )
    return out


def list_sync(db: sqlite3.Connection) -> dict:
    row = db.execute(
        "SELECT"
        " (SELECT COUNT(*) FROM docs) AS doc_count,"
        " (SELECT MAX(updated_at) FROM docs) AS max_updated_at,"
        " (SELECT COALESCE(MAX(sync_version), 0) FROM docs) AS max_sync_version,"
        " (SELECT COALESCE(SUM(sync_version), 0) FROM docs) AS sync_version_sum,"
        " (SELECT COUNT(*) FROM doc_folders) AS folder_count,"
        " (SELECT MAX(updated_at) FROM doc_folders) AS folder_max_updated_at"
    ).fetchone()
    return {
        "doc_count": int(row["doc_count"]),
        "max_updated_at": row["max_updated_at"],
        "max_sync_version": int(row["max_sync_version"]),
        "sync_version_sum": int(row["sync_version_sum"]),
        "folder_count": int(row["folder_count"]),
        "folder_max_updated_at": row["folder_max_updated_at"],
    }


@contextmanager
def edit(
    db,
    doc_id,
    revision,
    clock,
    *,
    content_revision: int | None = None,
    sync_version: int | None = None,
    bumps_content: bool = True,
    control: dict[str, bool] | None = None,
    snapshot_settings=None,
    snapshot_out: dict | None = None,
    undo_snapshot_id_box: dict[str, str | None] | None = None,
    history_action: history.Action | None = None,
):
    db.execute("BEGIN IMMEDIATE")
    try:
        row = get(db, doc_id)
        expected = content_revision if content_revision is not None else revision
        if expected is not None and expected != row["content_revision"]:
            raise ApiError(
                409,
                "revision_conflict",
                "文档已变更，请保留本地内容并重新载入",
                extra={
                    "revision": row["revision"],
                    "content_revision": row["content_revision"],
                    "sync_version": row["sync_version"],
                },
            )
        _check_sync_version(db, row, sync_version)
        yield row
        now = clock.now_iso()
        should_bump = control.get("bumps_content", bumps_content) if control is not None else bumps_content
        should_bump_sync = control.get("bumps_sync", True) if control is not None else True
        if should_bump:
            db.execute(
                "UPDATE docs SET revision=revision+1,content_revision=content_revision+1,"
                "sync_version=sync_version+1,updated_at=? WHERE id=?",
                (now, doc_id),
            )
        elif should_bump_sync:
            db.execute(
                "UPDATE docs SET sync_version=sync_version+1,updated_at=? WHERE id=?",
                (now, doc_id),
            )
        if history_action is not None:
            history_action.append(db, row, get(db, doc_id), now)
        if snapshot_settings is not None and snapshot_out is not None:
            undo_id = undo_snapshot_id_box.get("id") if undo_snapshot_id_box is not None else None
            snapshot_out["doc"] = detail(db, doc_id, snapshot_settings, undo_snapshot_id=undo_id)
        db.commit()
    except BaseException:
        db.rollback()
        raise


def snapshot(db, row, trigger, clock, *, meta: dict | None = None) -> str:
    snap_id = uid("snap_")
    version = db.execute(
        "SELECT COALESCE(MAX(version_no),0)+1 FROM doc_snapshots WHERE doc_id=?", (row["id"],)
    ).fetchone()[0]
    db.execute(
        "INSERT INTO doc_snapshots("
        "id,doc_id,version_no,trigger,title,content_md,doc_json,created_at,base_content_md,meta_json"
        ") VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            snap_id,
            row["id"],
            version,
            trigger,
            row["title"],
            row["content_md"],
            row["doc_json"],
            clock.now_iso(),
            row["base_content_md"],
            json.dumps(meta, ensure_ascii=False) if meta else None,
        ),
    )
    if trigger.startswith("before_"):
        summary_text = str(meta.get("summary") or "") if isinstance(meta, dict) else ""
        db.execute(
            "INSERT INTO doc_undo_steps(id, doc_id, snapshot_id, action, summary, created_at) VALUES(?, ?, ?, ?, ?, ?)",
            (uid("undo_"), row["id"], snap_id, trigger, summary_text, clock.now_iso()),
        )
    return snap_id


def _snapshot_accept_meta(db, doc_id: str, ann_ids: list[str], summary_text: str) -> dict:
    saved_anns = []
    for ann_id in dict.fromkeys(ann_ids):
        row = db.execute("SELECT * FROM doc_annotations WHERE doc_id=? AND id=?", (doc_id, ann_id)).fetchone()
        if row is None:
            continue
        saved_anns.append(
            {
                "id": row["id"],
                "kind": row["kind"],
                "status": row["status"],
                "quote_text": row["quote_text"],
                "start_pos": row["start_pos"],
                "end_pos": row["end_pos"],
                "context_before": row["context_before"],
                "context_after": row["context_after"],
                "anchor_valid": int(row["anchor_valid"]),
                "proposal_text": row["proposal_text"],
                "proposal_note": row["proposal_note"],
                "proposal_model": row["proposal_model"],
                "proposal_revision": row["proposal_revision"],
                "proposal_event_item_id": row["proposal_event_item_id"],
                "proposal_origin_verified": row["proposal_origin_verified"],
            }
        )
    active_anchors = [
        {
            "id": row["id"],
            "start_pos": row["start_pos"],
            "end_pos": row["end_pos"],
            "quote_text": row["quote_text"],
            "context_before": row["context_before"],
            "context_after": row["context_after"],
            "anchor_valid": int(row["anchor_valid"]),
        }
        for row in db.execute(
            "SELECT id,start_pos,end_pos,quote_text,context_before,context_after,anchor_valid"
            " FROM doc_annotations WHERE doc_id=? AND status IN ('open','proposed')",
            (doc_id,),
        ).fetchall()
    ]
    return {"summary": summary_text, "annotations": saved_anns, "active_anchors": active_anchors}


def _update_baseline_for_diff(baseline: str, old: str, new: str) -> str:
    if old == new:
        return baseline
    if baseline == old:
        return new
    inverse = [(tag, j1, j2, i1, i2) for tag, i1, i2, j1, j2 in document.opcodes(baseline, old)]
    updated = baseline
    for tag, i1, i2, j1, j2 in reversed(document.opcodes(old, new)):
        if tag == "equal":
            continue
        base_range = document.mapped_range(i1, i2, inverse)
        if base_range is not None:
            left, right = base_range
            if updated[left:right] == old[i1:i2]:
                updated = updated[:left] + new[j1:j2] + updated[right:]
    return updated


MAX_SOURCE_AGENT_LEN = 40


def normalize_source_name(raw: str | None, max_len: int = MAX_SOURCE_AGENT_LEN) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = re.sub(r"[\r\n\t\x85]+", " ", raw)
    cleaned = "".join(ch for ch in cleaned if unicodedata.category(ch) != "Cc")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_len].strip()


def normalize_doc_source_meta(
    source_meta: dict[str, str] | None,
    source: str,
    *,
    token_name: str = "",
) -> dict[str, str]:
    meta = dict(source_meta or {})
    clean_token_name = normalize_source_name(token_name)

    for key in ("agent", "source_agent", "token_name"):
        if key in meta:
            cleaned = normalize_source_name(meta[key])
            if cleaned:
                meta[key] = cleaned
            else:
                meta.pop(key, None)

    if source == "bot_push" and clean_token_name:
        meta["token_name"] = clean_token_name
        if not meta.get("agent") and not meta.get("source_agent"):
            meta["agent"] = clean_token_name

    return meta


def create(
    db,
    body: Create,
    source,
    settings,
    clock,
    *,
    token_name: str = "",
    actor=None,
    llm_call_id=None,
    reference_claim: tuple[str, int, str] | None = None,
) -> dict:
    title = body.title.strip()
    if not title:
        _, body_md = markdown_json.extract_frontmatter(body.content_md)
        h1 = re.search(r"^#\s+(.+?)\s*#*\s*$", body_md, re.M)
        title = h1.group(1)[:300] if h1 else "未命名文档"
    doc_id, now = uid("doc_"), clock.now_iso()
    normalized_meta = normalize_doc_source_meta(body.source_meta, source, token_name=token_name)
    meta = json.dumps(normalized_meta, ensure_ascii=False)
    if len(meta.encode()) > 16000:
        raise ApiError(422, "metadata_too_large", "来源信息过大")
    tags_json = json.dumps(body.tags, ensure_ascii=False)
    db.execute("BEGIN IMMEDIATE")
    try:
        folder_id = resolve_folder_input_in_tx(db, body.folder_id, body.folder_path, clock)
        db.execute(
            "INSERT INTO docs(id,title,content_md,base_content_md,status,source_type,"
            "source_meta_json,folder_id,tags_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                doc_id,
                title,
                body.content_md,
                body.content_md,
                "pending_review" if source == "bot_push" else "revising",
                source,
                meta,
                folder_id,
                tags_json,
                now,
                now,
            ),
        )
        row = get(db, doc_id)
        snap_id = snapshot(db, row, "initial", clock)
        event = history.Action("create", actor, snapshot_id=snap_id)
        if source == "ai_draft":
            event.model = normalized_meta.get("model")
            event.model_source = "server"
            event.llm_call_id = llm_call_id
        event.items.append(history.Item("create", {"source_type": source, "title": title}))
        event.append(db, None, row, now)
        if reference_claim is not None:
            references.finish_draft(db, clock, *reference_claim, doc_id)
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return detail(db, doc_id, settings)


def _register_casefold(db: sqlite3.Connection) -> None:
    db.create_function(
        "py_casefold",
        1,
        lambda value: value.casefold() if isinstance(value, str) else value,
        deterministic=True,
    )


def listing(db, settings, page, page_size, status, q, folder_id: str = "", tag: str = "") -> dict:
    _register_casefold(db)
    base_clauses, base_args = [], []
    if q:
        base_clauses.append("instr(lower(title),lower(?))>0")
        base_args.append(q)
    fid = (folder_id or "").strip()
    if fid == "unfiled":
        base_clauses.append("folder_id IS NULL")
    elif fid:
        base_clauses.append("(folder_id = ? OR folder_id IN (SELECT id FROM doc_folders WHERE parent_id = ?))")
        base_args.extend([fid, fid])
    base_where = " WHERE " + " AND ".join(base_clauses) if base_clauses else ""

    tag_groups: dict[str, list] = {}
    for row in db.execute("SELECT tags_json FROM docs" + base_where, base_args):
        seen_in_doc: set[str] = set()
        for item in _parse_tags_json(row["tags_json"]):
            key = item.casefold()
            if key in seen_in_doc:
                continue
            seen_in_doc.add(key)
            if key in tag_groups:
                tag_groups[key][1] += 1
            else:
                tag_groups[key] = [item, 1]
    tag_counts = [
        {"name": name, "count": count}
        for name, count in sorted(tag_groups.values(), key=lambda pair: (-pair[1], pair[0].casefold()))
    ]

    filter_clauses, filter_args = list(base_clauses), list(base_args)
    clean_tag = (tag or "").strip()
    if clean_tag:
        filter_clauses.append(
            "EXISTS (SELECT 1 FROM json_each(docs.tags_json) WHERE py_casefold(value) = py_casefold(?))"
        )
        filter_args.append(clean_tag)
    filter_where = " WHERE " + " AND ".join(filter_clauses) if filter_clauses else ""

    counts = dict.fromkeys(("all", "pending_review", "revising", "finalized"), 0)
    for row in db.execute(
        "SELECT status,COUNT(*) AS n FROM docs" + filter_where + " GROUP BY status",
        filter_args,
    ):
        raw_status = row["status"]
        key = raw_status if raw_status in ("pending_review", "finalized") else "revising"
        counts[key] += row["n"]
        counts["all"] += row["n"]

    clauses, args = list(filter_clauses), list(filter_args)
    if status == "revising":
        clauses.append("status='revising'")
    elif status in ("pending_review", "finalized"):
        clauses.append("status=?")
        args.append(status)
    elif status:
        raise ApiError(422, "invalid_status", "状态仅支持 pending_review、revising 或 finalized")
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    total = db.execute("SELECT COUNT(*) FROM docs" + where, args).fetchone()[0]
    items = db.execute(
        "SELECT * FROM docs" + where + " ORDER BY updated_at DESC,id LIMIT ? OFFSET ?",
        [*args, page_size, (page - 1) * page_size],
    ).fetchall()
    folder_items, unfiled_count, total_count = _folder_out_list(db)
    folder_paths = {item["id"]: item["path"] for item in folder_items}
    final_versions = _latest_final_versions_map(db, [r["id"] for r in items])
    return {
        "items": [
            summary(db, r, settings, folder_paths=folder_paths, latest_final_versions=final_versions) for r in items
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
        "status_counts": counts,
        "tags": tag_counts,
        "folders": folder_items,
        "unfiled_count": unfiled_count,
        "total_count": total_count,
        "sync": list_sync(db),
    }


def remap_annotations(db, doc_id, old, new, *, exclude_ids: set[str] | None = None):
    codes = document.opcodes(old, new)
    for ann in db.execute(
        "SELECT * FROM doc_annotations WHERE doc_id=? AND status IN ('open','proposed')", (doc_id,)
    ).fetchall():
        if exclude_ids and ann["id"] in exclude_ids:
            continue
        if not ann["anchor_valid"]:
            continue
        # A textual diff cannot prove which identical occurrence survived an
        # edit. Do not move a review instruction to a different copy.
        if ann["quote_text"] and (old.count(ann["quote_text"]) != 1 or new.count(ann["quote_text"]) != 1):
            db.execute("UPDATE doc_annotations SET anchor_valid=0 WHERE id=?", (ann["id"],))
            continue
        mapped = document.mapped_range(ann["start_pos"], ann["end_pos"], codes) if ann["kind"] != "full_doc" else None
        if mapped is None:
            db.execute("UPDATE doc_annotations SET anchor_valid=0 WHERE id=?", (ann["id"],))
        else:
            start, end = mapped
            db.execute(
                "UPDATE doc_annotations SET start_pos=?,end_pos=?,context_before=?,context_after=? WHERE id=?",
                (start, end, new[max(0, start - 60) : start], new[end : end + 60], ann["id"]),
            )


def save(db, doc_id, body: Patch, settings, clock, *, actor=None) -> dict:
    control = {"bumps_content": False, "bumps_sync": True}
    snapshot_out: dict = {}
    event = history.Action("save", actor)
    with edit(
        db,
        doc_id,
        body.revision,
        clock,
        content_revision=body.content_revision,
        sync_version=body.sync_version,
        bumps_content=False,
        control=control,
        snapshot_settings=settings,
        snapshot_out=snapshot_out,
        history_action=event,
    ) as row:
        base_changed = body.canonical_base_md is not None and body.canonical_base_md != row["base_content_md"]
        if base_changed:
            if markdown_json.canonical_equivalence_key(
                body.canonical_base_md
            ) != markdown_json.canonical_equivalence_key(row["base_content_md"]):
                raise ApiError(422, "baseline_not_equivalent", "格式归一化不能改变基准正文；请使用确认新基准操作")
        new_title = body.title if body.title is not None else row["title"]
        title_changed = new_title != row["title"]
        content = body.content_md if body.content_md is not None else row["content_md"]
        changed = content != row["content_md"]
        existing_tree = json.loads(row["doc_json"]) if row["doc_json"] else None
        doc_json_changed = "doc_json" in body.model_fields_set and body.doc_json != existing_tree
        status = body.status or ("revising" if (title_changed or changed or doc_json_changed) else row["status"])
        status_changed = status != row["status"]
        pending_count = 0
        if body.status == "finalized":
            pending_count = _check_finalize_guard(
                db,
                row,
                expected_content_rev=body.content_revision,
                expected_sync_ver=body.sync_version,
                confirm_pending=body.confirm_pending,
            )
        folder_id = row["folder_id"]
        if "folder_id" in body.model_fields_set or "folder_path" in body.model_fields_set:
            folder_id = resolve_folder_input_in_tx(db, body.folder_id, body.folder_path, clock)
        tags_json = (
            json.dumps(body.tags, ensure_ascii=False)
            if "tags" in body.model_fields_set and body.tags is not None
            else row["tags_json"]
        )
        folder_changed = folder_id != row["folder_id"]
        tags_changed = tags_json != row["tags_json"]
        if base_changed:
            db.execute("UPDATE docs SET base_content_md=? WHERE id=?", (body.canonical_base_md, doc_id))
        control["bumps_content"] = (
            title_changed or changed or doc_json_changed or base_changed or bool(body.commit_baseline)
        )
        tree = json.dumps(body.doc_json, ensure_ascii=False) if body.doc_json is not None else None
        if changed and body.doc_json is None:
            rebuilt = document.remap_json(existing_tree, row["content_md"], content)
            tree = json.dumps(rebuilt, ensure_ascii=False)
        if "doc_json" not in body.model_fields_set and not changed:
            tree = row["doc_json"]
        if changed:
            remap_annotations(db, doc_id, row["content_md"], content)
        elif doc_json_changed and document.semantic_marks(body.doc_json, content) != document.semantic_marks(
            existing_tree, content
        ):
            db.execute(
                "UPDATE doc_annotations SET anchor_valid=0 WHERE doc_id=? AND kind='full_doc' AND status='proposed'",
                (doc_id,),
            )
        db.execute(
            "UPDATE docs SET title=?,content_md=?,doc_json=?,status=?,folder_id=?,tags_json=? WHERE id=?",
            (new_title, content, tree, status, folder_id, tags_json, doc_id),
        )
        if body.commit_baseline:
            event.snapshot_id = snapshot(db, get(db, doc_id), "manual", clock)
            db.execute("UPDATE docs SET base_content_md=? WHERE id=?", (content, doc_id))
            event.items.append(history.Item("baseline", {"snapshot_id": event.snapshot_id}))
        wrote_final = False
        if body.status == "finalized":
            final_id, wrote_final = _archive_final_snapshot_if_needed(
                db, get(db, doc_id), clock, pending_count=pending_count
            )
            if status_changed or wrote_final:
                event.action = "finalize"
                event.snapshot_id = final_id
                event.items.append(history.Item("finalize", {"snapshot_id": final_id, "pending_count": pending_count}))
        elif status_changed and body.status:
            event.items.append(history.Item("status", {"before": row["status"], "after": status}))
        if title_changed or changed or doc_json_changed:
            evidence = {
                "changes": history.changes(row["content_md"], content),
                "editor_state_changed": doc_json_changed,
            }
            if title_changed:
                evidence["title"] = {"before": row["title"], "after": new_title}
            event.items.insert(0, history.Item("manual_edit", evidence, contributes=title_changed or changed))
        control["bumps_sync"] = bool(
            control["bumps_content"] or status_changed or folder_changed or tags_changed or wrote_final
        )
    return snapshot_out["doc"]


def top_existing_tags(db: sqlite3.Connection, limit: int = 50) -> list[str]:
    counts: dict[str, list] = {}
    for row in db.execute("SELECT tags_json FROM docs WHERE tags_json IS NOT NULL AND tags_json <> '[]'"):
        seen_in_doc: set[str] = set()
        for item in _parse_tags_json(row["tags_json"]):
            key = item.casefold()
            if key in seen_in_doc:
                continue
            seen_in_doc.add(key)
            if key in counts:
                counts[key][1] += 1
            else:
                counts[key] = [item, 1]
    ordered = sorted(counts.values(), key=lambda pair: (-pair[1], pair[0].casefold()))
    return [pair[0] for pair in ordered[:limit]]


def apply_auto_tags(
    db: sqlite3.Connection,
    doc_id: str,
    suggested: list[str],
    clock,
    *,
    mode: Literal["if_empty", "merge", "replace"],
) -> dict | None:
    cleaned_suggested = normalize_tags(suggested[:MAX_TAGS])
    db.execute("BEGIN IMMEDIATE")
    try:
        row = db.execute(
            "SELECT id, tags_json, content_revision, sync_version, updated_at FROM docs WHERE id=?",
            (doc_id,),
        ).fetchone()
        if row is None:
            db.rollback()
            if mode == "if_empty":
                return None
            raise not_found()
        raw_tags_json = (row["tags_json"] or "[]").strip()
        current_tags = _parse_tags_json(raw_tags_json)
        current_keys = {tag.casefold() for tag in current_tags}
        if mode == "if_empty":
            if raw_tags_json != "[]" or current_tags or not cleaned_suggested:
                db.rollback()
                return None
            final_tags = cleaned_suggested
        elif mode == "merge":
            merged = list(current_tags)
            seen = set(current_keys)
            for tag in cleaned_suggested:
                key = tag.casefold()
                if key in seen:
                    continue
                if len(merged) >= MAX_TAGS:
                    break
                seen.add(key)
                merged.append(tag)
            final_tags = normalize_tags(merged)
        else:
            final_tags = cleaned_suggested

        added = [tag for tag in final_tags if tag.casefold() not in current_keys]
        sync_ver = int(row["sync_version"])
        content_rev = int(row["content_revision"])
        updated_at = row["updated_at"]
        if final_tags != current_tags:
            updated_at = clock.now_iso()
            sync_ver += 1
            db.execute(
                "UPDATE docs SET tags_json=?, sync_version=sync_version+1, updated_at=? WHERE id=?",
                (json.dumps(final_tags, ensure_ascii=False), updated_at, doc_id),
            )
        db.commit()
        return {
            "tags": final_tags,
            "added": added,
            "sync_version": sync_ver,
            "content_revision": content_rev,
            "updated_at": updated_at,
        }
    except BaseException:
        db.rollback()
        raise


def update_status(db: sqlite3.Connection, doc_id: str, body: DocStatusPatch, settings, clock, *, actor=None) -> dict:
    control = {"bumps_content": False, "bumps_sync": False}
    snapshot_out: dict = {}
    event = history.Action("finalize" if body.status == "finalized" else "status", actor)
    with edit(
        db,
        doc_id,
        body.revision,
        clock,
        content_revision=body.content_revision,
        sync_version=body.sync_version,
        bumps_content=False,
        control=control,
        snapshot_settings=settings,
        snapshot_out=snapshot_out,
        history_action=event,
    ) as row:
        pending_count = 0
        if body.status == "finalized":
            pending_count = _check_finalize_guard(
                db,
                row,
                expected_content_rev=body.content_revision,
                expected_sync_ver=body.sync_version,
                confirm_pending=body.confirm_pending,
            )
        status_changed = body.status != row["status"]
        if status_changed:
            db.execute("UPDATE docs SET status=? WHERE id=?", (body.status, doc_id))
        wrote_final = False
        if body.status == "finalized":
            event.snapshot_id, wrote_final = _archive_final_snapshot_if_needed(
                db, get(db, doc_id), clock, pending_count=pending_count
            )
        if status_changed or wrote_final:
            event.items.append(
                history.Item(
                    event.action, {"before": row["status"], "after": body.status, "pending_count": pending_count}
                )
            )
        else:
            event.snapshot_id = None
        control["bumps_sync"] = bool(status_changed or wrote_final)
    return snapshot_out["doc"]


def update_meta(db: sqlite3.Connection, doc_id: str, body: DocMetaPatch, settings, clock) -> dict:
    if not (body.model_fields_set & {"folder_id", "folder_path", "tags"}):
        raise ApiError(422, "empty_meta_patch", "请至少指定 folder_id、folder_path 或 tags")
    db.execute("BEGIN IMMEDIATE")
    try:
        row = get(db, doc_id)
        folder_id = row["folder_id"]
        if "folder_id" in body.model_fields_set or "folder_path" in body.model_fields_set:
            folder_id = resolve_folder_input_in_tx(db, body.folder_id, body.folder_path, clock)
        tags_json = (
            json.dumps(body.tags, ensure_ascii=False)
            if "tags" in body.model_fields_set and body.tags is not None
            else row["tags_json"]
        )
        db.execute(
            "UPDATE docs SET folder_id=?,tags_json=?,sync_version=sync_version+1,updated_at=? WHERE id=?",
            (folder_id, tags_json, clock.now_iso(), doc_id),
        )
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return detail(db, doc_id, settings)


def validate_anchor(content, kind, start, end, quote):
    if (
        not (0 <= start <= end <= len(content))
        or content[start:end] != quote
        or (kind == "insert" and start != end)
        or (kind != "insert" and not quote)
    ):
        raise ApiError(409, "anchor_changed", "选区已变动，请重新选择位置")


def remap_replacement(db, doc_id, new, start, end, replacement_length):
    """A reviewed replacement has known boundaries, unlike free text edits.

    Preserve a pending insertion exactly after a replaced paragraph even when
    the old/new paragraph shares no character. Overlapping anchors still fail.
    """
    delta = replacement_length - (end - start)
    for ann in db.execute(
        "SELECT * FROM doc_annotations WHERE doc_id=? AND status IN ('open','proposed') AND anchor_valid=1",
        (doc_id,),
    ).fetchall():
        left, right = ann["start_pos"], ann["end_pos"]
        if ann["kind"] == "full_doc":
            mapped = None
        elif right <= start:
            mapped = (left, right)
        elif left >= end:
            mapped = (left + delta, right + delta)
        else:
            mapped = None
        if mapped is None or new[mapped[0] : mapped[1]] != ann["quote_text"]:
            db.execute("UPDATE doc_annotations SET anchor_valid=0 WHERE id=?", (ann["id"],))
        else:
            left, right = mapped
            db.execute(
                "UPDATE doc_annotations SET start_pos=?,end_pos=?,context_before=?,context_after=? WHERE id=?",
                (left, right, new[max(0, left - 60) : left], new[right : right + 60], ann["id"]),
            )


def anchors_overlap(left, right, other_left, other_right):
    if left == right:
        return other_left < left < other_right or left == other_left == other_right
    if other_left == other_right:
        return left < other_left < right
    return max(left, other_left) < min(right, other_right)


def add_annotation(db, doc_id, body: Annotation, clock, *, actor=None) -> dict:
    ann_id = uid("ann_")
    event = history.Action("comment", actor)
    with edit(
        db,
        doc_id,
        body.revision,
        clock,
        content_revision=body.content_revision,
        bumps_content=False,
        history_action=event,
    ) as row:
        content = row["content_md"]
        validate_anchor(content, body.kind, body.start, body.end, body.quote_text)
        for existing in db.execute(
            "SELECT * FROM doc_annotations WHERE doc_id=? AND anchor_valid=1 AND status IN ('open','proposed')",
            (doc_id,),
        ):
            if existing["kind"] == "full_doc":
                continue
            if anchors_overlap(body.start, body.end, existing["start_pos"], existing["end_pos"]):
                raise ApiError(
                    409,
                    "annotation_overlap",
                    "该选区与已有批注重叠，请调整范围或直接编辑已有批注",
                )
        now = clock.now_iso()
        db.execute(
            "INSERT INTO doc_annotations(id,doc_id,kind,anchor_id,quote_text,context_before,"
            "context_after,start_pos,end_pos,instruction,status,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,'open',?,?)",
            (
                ann_id,
                doc_id,
                body.kind,
                body.anchor_id or ann_id,
                body.quote_text,
                content[max(0, body.start - 60) : body.start],
                content[body.end : body.end + 60],
                body.start,
                body.end,
                body.instruction,
                now,
                now,
            ),
        )
        db.execute("UPDATE docs SET status='revising' WHERE id=?", (doc_id,))
        event.items.append(
            history.Item(
                "comment",
                {
                    "range": [body.start, body.end],
                    "kind": body.kind,
                    "instruction": body.instruction,
                    "anchor_valid": True,
                },
                ann_id,
            )
        )
    return annotation_out(get_annotation(db, doc_id, ann_id))


def get_annotation(db, doc_id, ann_id):
    row = db.execute("SELECT * FROM doc_annotations WHERE doc_id=? AND id=?", (doc_id, ann_id)).fetchone()
    if row is None:
        raise not_found()
    return row


def apply_annotation(db, doc_id, ann, action, clock):
    ann_id = ann["id"]
    if action == "reject":
        if ann["status"] != "proposed":
            raise ApiError(409, "proposal_not_pending", "只可驳回待验收提案")
        db.execute(
            "UPDATE doc_annotations SET status=?,proposal_text=NULL,proposal_note=NULL,proposal_model=NULL,"
            "proposal_event_item_id=NULL,"
            "version=version+1,updated_at=? WHERE id=?",
            ("rejected" if ann["kind"] == "full_doc" else "open", clock.now_iso(), ann_id),
        )
        return _decision_item(ann, action, "", "")
    if ann["status"] != "proposed" or ann["proposal_text"] is None or not ann["anchor_valid"]:
        raise ApiError(409, "anchor_changed", "锚点已变动·仅供参考，请复制建议或重新定位")
    doc = get(db, doc_id)
    start, end = ann["start_pos"], ann["end_pos"]
    if doc["content_md"][start:end] != ann["quote_text"]:
        raise ApiError(409, "anchor_changed", "原文已改变，请重新定位")
    new = doc["content_md"][:start] + ann["proposal_text"] + doc["content_md"][end:]
    # The comparison baseline follows accepted AI changes only where that range
    # was untouched by the human. Other human edits remain visible. Never reset
    # the whole baseline merely because a proposal was accepted.
    if ann["kind"] == "full_doc":
        baseline = _update_baseline_for_diff(doc["base_content_md"], doc["content_md"], new)
    else:
        baseline = doc["base_content_md"]
        inverse = [(tag, j1, j2, i1, i2) for tag, i1, i2, j1, j2 in document.opcodes(baseline, doc["content_md"])]
        base_range = document.mapped_range(start, end, inverse)
        if base_range is not None:
            left, right = base_range
            if baseline[left:right] == ann["quote_text"]:
                baseline = baseline[:left] + ann["proposal_text"] + baseline[right:]
    try:
        Create.bound_content(new)
    except ValueError as exc:
        raise ApiError(422, "content_too_large", "采纳后正文超出 2 MiB 限制，请缩短建议") from exc
    tree = document.replace_json(
        json.loads(doc["doc_json"]) if doc["doc_json"] else None, doc["content_md"], start, end, ann["proposal_text"]
    )
    db.execute(
        "UPDATE doc_annotations SET status='accepted',version=version+1,updated_at=? WHERE id=?",
        (clock.now_iso(), ann_id),
    )
    remap_replacement(db, doc_id, new, start, end, len(ann["proposal_text"]))
    db.execute(
        "UPDATE docs SET content_md=?,base_content_md=?,doc_json=?,status='revising' WHERE id=?",
        (new, baseline, json.dumps(tree, ensure_ascii=False) if tree else None, doc_id),
    )
    return _decision_item(ann, action, doc["content_md"], new, verified=bool(ann["proposal_origin_verified"]))


def apply_partial_full_doc(
    db, doc_id: str, ann_id: str, partial_text: str, remaining_proposal_text: str | None, clock
) -> str:
    ann = get_annotation(db, doc_id, ann_id)
    doc = get(db, doc_id)
    if (
        ann["status"] != "proposed"
        or ann["proposal_text"] is None
        or not ann["anchor_valid"]
        or ann["start_pos"] != 0
        or ann["end_pos"] != len(doc["content_md"])
        or doc["content_md"] != ann["quote_text"]
    ):
        raise ApiError(409, "anchor_changed", "原文已改变，请重新定位")
    try:
        Create.bound_content(partial_text)
        if remaining_proposal_text is not None:
            Create.bound_content(remaining_proposal_text)
    except ValueError as exc:
        raise ApiError(422, "content_too_large", "采纳后正文超出 2 MiB 限制，请缩短建议") from exc
    completing = remaining_proposal_text is None or remaining_proposal_text == partial_text
    summary_text = "完成全文提案采纳" if completing else "采纳全文提案片段"
    snap_id = snapshot(db, doc, "before_accept", clock, meta=_snapshot_accept_meta(db, doc_id, [ann_id], summary_text))
    if partial_text != doc["content_md"]:
        baseline = _update_baseline_for_diff(doc["base_content_md"], doc["content_md"], partial_text)
        tree = document.remap_json(
            json.loads(doc["doc_json"]) if doc["doc_json"] else None, doc["content_md"], partial_text
        )
        remap_annotations(db, doc_id, doc["content_md"], partial_text, exclude_ids={ann_id})
        db.execute(
            "UPDATE docs SET content_md=?,base_content_md=?,doc_json=?,status='revising' WHERE id=?",
            (partial_text, baseline, json.dumps(tree, ensure_ascii=False) if tree else None, doc_id),
        )
    now = clock.now_iso()
    if completing:
        db.execute(
            "UPDATE doc_annotations SET status='accepted',version=version+1,updated_at=? WHERE id=?",
            (now, ann_id),
        )
    else:
        db.execute(
            "UPDATE doc_annotations SET status='proposed',quote_text=?,start_pos=0,end_pos=?,"
            "context_before='',context_after='',anchor_valid=1,proposal_text=?,version=version+1,updated_at=?"
            " WHERE id=?",
            (partial_text, len(partial_text), remaining_proposal_text, now, ann_id),
        )
    return snap_id


def _decision_item(ann, action, before, after, *, partial=False, verified=True):
    changes = []
    if action == "accept" and ann["kind"] != "full_doc":
        start, end = ann["start_pos"], ann["end_pos"]
        text = ann["proposal_text"]
        old = before[start:end]
        if old != text:
            changes.append(
                {
                    "before_range": [start, end],
                    "after_range": [start, start + len(text)],
                    "before": old,
                    "after": text,
                }
            )
    elif action == "accept":
        changes = history.changes(before, after)
    detail = history.proposal_range(ann)
    detail.update(changes=changes, status_before=ann["status"])
    if partial or not verified:
        detail["proposal_match_verified"] = verified
    return history.Item(
        "partial_accept" if partial else action,
        detail,
        ann["id"],
        ann["proposal_event_item_id"],
        bool(changes),
    )


def _edits_in_original(before, after):
    """Compare edit coordinates in the common original, where omission cannot shift offsets."""
    return {
        (left, right, after[start:end])
        for tag, left, right, start, end in document.opcodes(before, after)
        if tag != "equal"
    }


def change_annotation(db, doc_id, ann_id, body: AnnotationPatch, settings, clock, *, actor=None):
    undo_box: dict[str, str | None] = {"id": None}
    snapshot_out: dict = {}
    control = {"bumps_content": body.action == "accept"}
    event = history.Action(body.action or "comment_edit", actor)
    with edit(
        db,
        doc_id,
        body.revision,
        clock,
        content_revision=body.content_revision,
        bumps_content=False,
        control=control,
        snapshot_settings=settings,
        snapshot_out=snapshot_out,
        undo_snapshot_id_box=undo_box,
        history_action=event,
    ) as row:
        ann = get_annotation(db, doc_id, ann_id)
        if body.expected_version is not None and int(ann["version"]) != body.expected_version:
            raise ApiError(
                409,
                "proposal_stale",
                "该批注的修订提案已更新，请重新审阅后再操作",
                extra={
                    "annotation_id": ann_id,
                    "expected_version": body.expected_version,
                    "current_version": int(ann["version"]),
                    "sync_version": int(row["sync_version"]),
                },
            )
        if body.partial_text is not None or body.remaining_proposal_text is not None:
            if body.action != "accept" or ann["kind"] != "full_doc" or body.partial_text is None:
                raise ApiError(422, "invalid_partial_accept", "部分采纳仅支持对全文提案执行 accept 并传入 partial_text")
            if body.partial_text == row["content_md"]:
                control["bumps_content"] = False
            undo_box["id"] = apply_partial_full_doc(
                db, doc_id, ann_id, body.partial_text, body.remaining_proposal_text, clock
            )
            baseline = row["content_md"]
            offered = _edits_in_original(baseline, ann["proposal_text"])
            chosen = _edits_in_original(baseline, body.partial_text)
            verified = bool(ann["proposal_origin_verified"]) and chosen <= offered
            event.items.append(
                _decision_item(ann, "accept", row["content_md"], body.partial_text, partial=True, verified=verified)
            )
            event.items[-1].detail["remaining"] = get_annotation(db, doc_id, ann_id)["status"] == "proposed"
            if body.remaining_proposal_text is not None and event.items[-1].detail["remaining"]:
                remaining = _edits_in_original(baseline, body.remaining_proposal_text)
                db.execute(
                    "UPDATE doc_annotations SET proposal_origin_verified=? WHERE id=?",
                    (verified and chosen <= remaining <= offered, ann_id),
                )
        elif body.action:
            if body.action == "accept":
                summary_text = "采纳全文提案" if ann["kind"] == "full_doc" else "采纳局部提案"
                undo_box["id"] = snapshot(
                    db, row, "before_accept", clock, meta=_snapshot_accept_meta(db, doc_id, [ann_id], summary_text)
                )
            event.items.append(apply_annotation(db, doc_id, ann, body.action, clock))
        else:
            if body.start is not None or body.end is not None or body.quote_text is not None:
                if ann["kind"] == "full_doc":
                    raise ApiError(422, "invalid_reanchor", "全文提案不能重锚")
                start = body.start if body.start is not None else ann["start_pos"]
                end = body.end if body.end is not None else ann["end_pos"]
                quote = body.quote_text if body.quote_text is not None else ann["quote_text"]
                validate_anchor(row["content_md"], ann["kind"], start, end, quote)
                for other in db.execute(
                    "SELECT * FROM doc_annotations WHERE doc_id=? AND id<>?"
                    " AND kind<>'full_doc' AND anchor_valid=1 AND status IN ('open','proposed')",
                    (doc_id, ann_id),
                ):
                    if anchors_overlap(start, end, other["start_pos"], other["end_pos"]):
                        raise ApiError(
                            409,
                            "annotation_overlap",
                            "该选区与已有批注重叠，请调整范围或直接编辑已有批注",
                        )
                db.execute(
                    "UPDATE doc_annotations SET start_pos=?,end_pos=?,quote_text=?,context_before=?,"
                    "context_after=?,anchor_valid=1,proposal_text=NULL,proposal_note=NULL,"
                    "proposal_model=NULL,proposal_event_item_id=NULL,status='open' WHERE id=?",
                    (
                        start,
                        end,
                        quote,
                        row["content_md"][max(0, start - 60) : start],
                        row["content_md"][end : end + 60],
                        ann_id,
                    ),
                )
            if body.instruction is not None:
                db.execute(
                    "UPDATE doc_annotations SET instruction=?,status=?,proposal_text=NULL,"
                    "proposal_note=NULL,proposal_model=NULL,proposal_event_item_id=NULL WHERE id=?",
                    (body.instruction, "rejected" if ann["kind"] == "full_doc" else "open", ann_id),
                )
            db.execute(
                "UPDATE doc_annotations SET version=version+1,updated_at=? WHERE id=?", (clock.now_iso(), ann_id)
            )
            updated = get_annotation(db, doc_id, ann_id)
            detail = {
                "before": history.proposal_range(ann),
                "after": history.proposal_range(updated),
                "instruction_before": ann["instruction"],
                "instruction_after": updated["instruction"],
            }
            event.items.append(history.Item("comment_edit", detail, ann_id, ann["proposal_event_item_id"]))
        event.snapshot_id = undo_box["id"]
    return snapshot_out["doc"]


def batch_annotations(db, doc_id: str, body: Batch, settings, clock, *, actor=None) -> dict:
    undo_box: dict[str, str | None] = {"id": None}
    snapshot_out: dict = {}
    control = {"bumps_content": False, "bumps_sync": False}
    event = history.Action(f"batch_{body.action}", actor)
    with edit(
        db,
        doc_id,
        body.revision,
        clock,
        content_revision=body.content_revision,
        bumps_content=False,
        control=control,
        snapshot_settings=settings,
        snapshot_out=snapshot_out,
        undo_snapshot_id_box=undo_box,
        history_action=event,
    ) as row:
        anns = [get_annotation(db, doc_id, ann_id) for ann_id in dict.fromkeys(body.annotation_ids)]
        if body.expected_versions is not None:
            for ann in anns:
                ann_id = ann["id"]
                if ann_id not in body.expected_versions:
                    raise ApiError(
                        409,
                        "proposal_stale",
                        "批量操作缺少批注提案版本，请刷新后重新审阅",
                        extra={"annotation_id": ann_id, "sync_version": int(row["sync_version"])},
                    )
                expected_ver = body.expected_versions[ann_id]
                if int(ann["version"]) != expected_ver:
                    raise ApiError(
                        409,
                        "proposal_stale",
                        "部分待验收提案已更新，请重新审阅后再批量操作",
                        extra={
                            "annotation_id": ann_id,
                            "expected_version": expected_ver,
                            "current_version": int(ann["version"]),
                            "sync_version": int(row["sync_version"]),
                        },
                    )
        eligible = [
            ann for ann in anns if ann["status"] == "proposed" and (body.action == "reject" or ann["anchor_valid"])
        ]
        control["bumps_content"] = bool(body.action == "accept" and eligible)
        if body.action == "accept" and eligible:
            meta = _snapshot_accept_meta(db, doc_id, [a["id"] for a in eligible], f"批量采纳 {len(eligible)} 条提案")
            undo_box["id"] = snapshot(db, row, "before_batch_accept", clock, meta=meta)
            event.snapshot_id = undo_box["id"]
        for ann in eligible:
            fresh = get_annotation(db, doc_id, ann["id"])
            if fresh["status"] != "proposed" or (body.action == "accept" and not fresh["anchor_valid"]):
                continue
            event.items.append(apply_annotation(db, doc_id, fresh, body.action, clock))
        control["bumps_sync"] = bool(event.items)
    return snapshot_out["doc"]


def restore_snapshot(db, doc_id: str, snap_id: str, body: RestoreSnapshot, settings, clock, *, actor=None) -> dict:
    snapshot_out: dict = {}
    event = history.Action("undo" if body.reopen_annotation_ids else "restore", actor, snapshot_id=snap_id)
    with edit(
        db,
        doc_id,
        body.revision,
        clock,
        content_revision=body.content_revision,
        bumps_content=True,
        snapshot_settings=settings,
        snapshot_out=snapshot_out,
        history_action=event,
    ) as row:
        snap = db.execute("SELECT * FROM doc_snapshots WHERE doc_id=? AND id=?", (doc_id, snap_id)).fetchone()
        if snap is None:
            raise ApiError(404, "not_found", "版本不存在")
        snapshot(db, row, "before_restore", clock, meta={"summary": f"恢复到 v{snap['version_no']} 前备份"})
        snap_content = snap["content_md"]
        event.items.append(
            history.Item(
                event.action,
                {
                    "changes": history.changes(row["content_md"], snap_content),
                    "title": {"before": row["title"], "after": snap["title"]},
                    "snapshot_version": snap["version_no"],
                },
                contributes=row["content_md"] != snap_content or row["title"] != snap["title"],
            )
        )
        target_base = (
            snap["base_content_md"]
            if (body.reopen_annotation_ids and snap["base_content_md"] is not None)
            else snap_content
        )
        remap_annotations(db, doc_id, row["content_md"], snap_content)
        db.execute(
            "UPDATE docs SET title=?,content_md=?,base_content_md=?,doc_json=?,status='revising' WHERE id=?",
            (snap["title"], snap_content, target_base, snap["doc_json"], doc_id),
        )
        if body.reopen_annotation_ids:
            reopen_ids = list(dict.fromkeys(body.reopen_annotation_ids))
            reopen_set = set(reopen_ids)
            snap_meta = json.loads(snap["meta_json"]) if snap["meta_json"] else {}
            for rec in snap_meta.get("active_anchors", []):
                if rec["id"] in reopen_set:
                    continue
                if not rec["anchor_valid"]:
                    continue
                if (
                    0 <= rec["start_pos"] <= rec["end_pos"] <= len(snap_content)
                    and snap_content[rec["start_pos"] : rec["end_pos"]] == rec["quote_text"]
                ):
                    db.execute(
                        "UPDATE doc_annotations SET start_pos=?,end_pos=?,context_before=?,context_after=?,"
                        "anchor_valid=1 WHERE doc_id=? AND id=? AND status IN ('open','proposed')",
                        (
                            rec["start_pos"],
                            rec["end_pos"],
                            rec["context_before"],
                            rec["context_after"],
                            doc_id,
                            rec["id"],
                        ),
                    )
            saved_by_id = {rec["id"]: rec for rec in snap_meta.get("annotations", [])}
            now = clock.now_iso()
            for ann_id in reopen_ids:
                current_ann = db.execute(
                    "SELECT * FROM doc_annotations WHERE doc_id=? AND id=?", (doc_id, ann_id)
                ).fetchone()
                if current_ann is None:
                    continue
                rec = saved_by_id.get(ann_id)
                if rec is not None:
                    valid = (
                        1
                        if (
                            rec["anchor_valid"]
                            and 0 <= rec["start_pos"] <= rec["end_pos"] <= len(snap_content)
                            and snap_content[rec["start_pos"] : rec["end_pos"]] == rec["quote_text"]
                        )
                        else 0
                    )
                    db.execute(
                        "UPDATE doc_annotations SET status='proposed',quote_text=?,start_pos=?,end_pos=?,"
                        "context_before=?,context_after=?,anchor_valid=?,proposal_text=?,proposal_note=?,"
                        "proposal_model=?,proposal_revision=?,proposal_event_item_id=?,proposal_origin_verified=?,"
                        "version=version+1,updated_at=? WHERE id=?",
                        (
                            rec["quote_text"],
                            rec["start_pos"],
                            rec["end_pos"],
                            rec["context_before"],
                            rec["context_after"],
                            valid,
                            rec["proposal_text"],
                            rec["proposal_note"],
                            rec["proposal_model"],
                            rec["proposal_revision"],
                            rec.get("proposal_event_item_id"),
                            rec.get("proposal_origin_verified", 1),
                            now,
                            ann_id,
                        ),
                    )
                elif current_ann["proposal_text"] is not None:
                    if current_ann["kind"] == "full_doc":
                        db.execute(
                            "UPDATE doc_annotations SET status='proposed',quote_text=?,start_pos=0,end_pos=?,"
                            "context_before='',context_after='',anchor_valid=1,version=version+1,updated_at=?"
                            " WHERE id=?",
                            (snap_content, len(snap_content), now, ann_id),
                        )
                    else:
                        s_pos, e_pos = current_ann["start_pos"], current_ann["end_pos"]
                        valid = (
                            1
                            if (
                                0 <= s_pos <= e_pos <= len(snap_content)
                                and snap_content[s_pos:e_pos] == current_ann["quote_text"]
                            )
                            else 0
                        )
                        db.execute(
                            "UPDATE doc_annotations SET status='proposed',anchor_valid=?,version=version+1,"
                            "updated_at=? WHERE id=?",
                            (valid, now, ann_id),
                        )
                updated = get_annotation(db, doc_id, ann_id)
                if updated["status"] == "proposed":
                    event.items.append(
                        history.Item(
                            "reopen", history.proposal_range(updated), ann_id, updated["proposal_event_item_id"]
                        )
                    )
    return snapshot_out["doc"]


def _check_local_overlap(db, doc_id: str, start: int, end: int) -> None:
    for existing in db.execute(
        "SELECT start_pos,end_pos FROM doc_annotations"
        " WHERE doc_id=? AND kind<>'full_doc' AND anchor_valid=1 AND status IN ('open','proposed')",
        (doc_id,),
    ):
        if anchors_overlap(start, end, existing["start_pos"], existing["end_pos"]):
            raise ApiError(
                409,
                "annotation_overlap",
                "该选区与已有批注或提案重叠，请调整范围或先处理已有批注",
            )


def _insert_local_proposal_annotation(
    db, doc_id: str, content: str, start: int, end: int, quote: str, instruction: str, clock
) -> str:
    _check_local_overlap(db, doc_id, start, end)
    ann_id, now = uid("ann_"), clock.now_iso()
    db.execute(
        "INSERT INTO doc_annotations(id,doc_id,kind,anchor_id,quote_text,context_before,"
        "context_after,start_pos,end_pos,instruction,status,version,created_at,updated_at)"
        " VALUES(?,?,'modify',?,?,?,?,?,?,?,'open',0,?,?)",
        (
            ann_id,
            doc_id,
            ann_id,
            quote,
            content[max(0, start - 60) : start],
            content[end : end + 60],
            start,
            end,
            instruction,
            now,
            now,
        ),
    )
    return ann_id


def store_proposals(
    db,
    doc_id,
    revision,
    proposals: list[Proposal],
    model,
    settings,
    clock,
    *,
    content_revision: int | None = None,
    created_ids_out: list[str] | None = None,
    actor: history.Actor | None = None,
    model_source: str = "declared",
    history_model: str | None = None,
    expected_versions: dict[str, int] | None = None,
    llm_call_id: int | None = None,
):
    snapshot_out: dict = {}
    event = history.Action("propose", actor, history_model, model_source if history_model else None)
    event.llm_call_id = llm_call_id
    control = {"bumps_sync": True}
    if actor is not None and model_source == "declared":
        payload = [actor.kind, actor.id, history_model, [proposal.model_dump() for proposal in proposals]]
        event.request_fingerprint = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    with edit(
        db,
        doc_id,
        revision,
        clock,
        content_revision=content_revision,
        bumps_content=False,
        control=control,
        snapshot_settings=settings,
        snapshot_out=snapshot_out,
        history_action=event,
    ) as row:
        if (
            event.request_fingerprint
            and db.execute(
                "SELECT 1 FROM doc_revision_events WHERE doc_id=? AND sync_after=? AND request_fingerprint=?",
                (doc_id, row["sync_version"], event.request_fingerprint),
            ).fetchone()
        ):
            control["bumps_sync"] = False
            return detail(db, doc_id, settings)
        content = row["content_md"]
        marks: list[dict] | None = None
        semantics_map: dict[str, dict[str, str]] | None = None
        seen = set()
        for prop in proposals:
            target_count = sum(
                (
                    prop.mode == "full_doc",
                    prop.annotation_id is not None,
                    prop.mark_index is not None,
                    prop.quote_text is not None,
                )
            )
            if target_count != 1:
                raise ApiError(
                    422,
                    "invalid_proposal_target",
                    "每条提案须在 annotation_id、mark_index、quote_text、mode='full_doc' 中严格四选一",
                )
            if (prop.context_before or prop.context_after) and prop.quote_text is None:
                raise ApiError(
                    422, "invalid_proposal_target", "context_before / context_after 仅可配合 quote_text 使用"
                )
            if prop.mode == "full_doc":
                ann_id, now = uid("ann_"), clock.now_iso()
                db.execute(
                    "INSERT INTO doc_annotations(id,doc_id,kind,anchor_id,quote_text,start_pos,end_pos,"
                    "instruction,status,version,created_at,updated_at)"
                    " VALUES(?,?,'full_doc',?,?,0,?,'全文修订提案','open',0,?,?)",
                    (ann_id, doc_id, ann_id, content, len(content), now, now),
                )
            elif prop.mark_index is not None:
                if marks is None:
                    tree = json.loads(row["doc_json"]) if row["doc_json"] else None
                    marks = document.semantic_marks(tree, content)
                if not (1 <= prop.mark_index <= len(marks)):
                    raise ApiError(
                        422,
                        "mark_not_found",
                        f"标记序号 #{prop.mark_index} 不存在（当前共 {len(marks)} 处语义标记）",
                    )
                mark = marks[prop.mark_index - 1]
                start, end, quote = mark["start"], mark["end"], mark["text"]
                raw_slice = (
                    content[start:end]
                    if start is not None and end is not None and 0 <= start < end <= len(content)
                    else ""
                )
                if (
                    start is None
                    or end is None
                    or not quote
                    or not raw_slice
                    or (raw_slice != quote and not markdown_json.raw_slice_matches_decoded(raw_slice, quote))
                ):
                    raise ApiError(409, "anchor_changed", "标记位置已变动，请重新读取文档")
                type_ordinal = sum(1 for m in marks[: prop.mark_index] if m["type"] == mark["type"])
                if semantics_map is None:
                    semantics_map = resolve_mark_semantics_map(db)
                spec = semantics_map.get(mark["type"], {})
                label = spec.get("label") or MARK_LABELS.get(mark["type"], mark["type"])
                custom_inst = (spec.get("instruction") or "").strip()
                instruction = (
                    f"[针对{label}第 {type_ordinal} 处：{custom_inst}]"
                    if custom_inst
                    else f"[针对{label}第 {type_ordinal} 处]"
                )
                ann_id = _insert_local_proposal_annotation(
                    db, doc_id, content, start, end, raw_slice, instruction, clock
                )
            elif prop.quote_text is not None:
                quote = prop.quote_text
                if not quote:
                    raise ApiError(422, "empty_quote", "quote_text 不能为空")
                matches: list[tuple[int, int]] = []
                pos = 0
                while True:
                    idx = content.find(quote, pos)
                    if idx < 0:
                        break
                    matches.append((idx, idx + len(quote)))
                    pos = idx + 1
                if not matches:
                    raise ApiError(422, "quote_not_found", "正文中未找到指定的 quote_text，请核对原文或改用 mark_index")
                if len(matches) > 1:
                    cb = prop.context_before or ""
                    ca = prop.context_after or ""
                    if not cb and not ca:
                        raise ApiError(
                            409,
                            "ambiguous_quote",
                            f"quote_text 在正文中匹配到 {len(matches)} 处，请补充 context_before / context_after 消歧，"
                            "或改用 mark_index",
                        )
                    filtered = [
                        (s, e)
                        for s, e in matches
                        if (not cb or content[:s].endswith(cb)) and (not ca or content[e:].startswith(ca))
                    ]
                    if not filtered:
                        before_win = max(len(cb) + 40, 120)
                        after_win = max(len(ca) + 40, 120)
                        filtered = [
                            (s, e)
                            for s, e in matches
                            if (not cb or cb in content[max(0, s - before_win) : s])
                            and (not ca or ca in content[e : e + after_win])
                        ]
                    if not filtered:
                        raise ApiError(
                            422, "quote_not_found", "未找到匹配上下文的 quote_text，请核对原文或改用 mark_index"
                        )
                    if len(filtered) > 1:
                        raise ApiError(
                            409,
                            "ambiguous_quote",
                            f"补充上下文后仍匹配到 {len(filtered)} 处，请提供更长上下文或改用 mark_index",
                        )
                    matches = filtered
                start, end = matches[0]
                ann_id = _insert_local_proposal_annotation(
                    db, doc_id, content, start, end, quote, "[针对原文片段局部修订]", clock
                )
            else:
                ann_id = prop.annotation_id
                ann = get_annotation(db, doc_id, ann_id)
                if expected_versions is not None and expected_versions.get(ann_id) != ann["version"]:
                    raise ApiError(409, "proposal_stale", "批注已变更，请刷新后重试")
                if ann["kind"] == "full_doc":
                    raise ApiError(422, "invalid_proposal_mode", "全文提案请使用 full_doc 模式")
                if not ann["anchor_valid"] or ann["status"] not in {"open", "proposed"}:
                    raise ApiError(409, "anchor_changed", "批注已失效或已验收")
                if ann["kind"] == "delete" and prop.text:
                    raise ApiError(422, "delete_proposal_nonempty", "删除提案不能添加新文字")
            if ann_id in seen:
                raise ApiError(422, "duplicate_proposal", "同一批注只能提交一次提案")
            seen.add(ann_id)
            if created_ids_out is not None:
                created_ids_out.append(ann_id)
            prop_mode = (
                "full_doc"
                if prop.mode == "full_doc"
                else (
                    "mark"
                    if prop.mark_index is not None
                    else ("quote" if prop.quote_text is not None else "annotation")
                )
            )
            prop_now = clock.now_iso()
            ann = get_annotation(db, doc_id, ann_id)
            evidence = history.proposal_range(ann)
            before = ann["quote_text"]
            evidence.update(
                changes=history.changes(before, prop.text),
                note=prop.note,
                range_offset=ann["start_pos"],
                annotation_version=ann["version"] + 1,
            )
            event.items.append(
                history.Item(
                    "propose",
                    evidence,
                    ann_id,
                    ann["proposal_event_item_id"],
                    search_text=ann["instruction"],
                    becomes_proposal=True,
                )
            )
            db.execute(
                "UPDATE doc_annotations SET proposal_text=?,proposal_note=?,proposal_model=?,"
                "proposal_revision=?,status='proposed',version=version+1,updated_at=? WHERE id=?",
                (prop.text, prop.note, model, row["revision"], prop_now, ann_id),
            )
            db.execute(
                "INSERT INTO doc_proposals("
                "id, doc_id, annotation_id, mode, proposal_text, proposal_note, "
                "proposal_model, base_revision, status, created_at, updated_at"
                ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'proposed', ?, ?)",
                (
                    uid("prop_"),
                    doc_id,
                    ann_id,
                    prop_mode,
                    prop.text,
                    prop.note or "",
                    model,
                    row["revision"],
                    prop_now,
                    prop_now,
                ),
            )
        db.execute("UPDATE docs SET status='revising' WHERE id=?", (doc_id,))
    return snapshot_out["doc"]

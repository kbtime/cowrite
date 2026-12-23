"""Append-only, document-scoped evidence for collaboration actions."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field

from app.deps import ActorContext, CurrentUser
from app.docs import document
from app.errors import not_found


@dataclass(frozen=True)
class Actor:
    kind: str
    id: int | None = None
    label: str | None = None

    @classmethod
    def from_user(cls, user: CurrentUser) -> Actor:
        return cls("local_user" if user.id == 0 else "user", user.id, user.display_name)

    @classmethod
    def from_context(cls, actor: ActorContext) -> Actor:
        if actor.token_id is not None:
            return cls("agent_token", actor.token_id, actor.token_name)
        if actor.role == "bot":
            return cls("local_agent")
        if actor.user is not None:
            return cls.from_user(actor.user)
        return cls("unrecorded")


def changes(before: str, after: str) -> list[dict]:
    if before == after:
        return []
    return [
        {"before_range": [i, j], "after_range": [k, end], "before": before[i:j], "after": after[k:end]}
        for tag, i, j, k, end in document.opcodes(before, after)
        if tag != "equal"
    ]


def proposal_range(ann: sqlite3.Row) -> dict:
    return {
        "range": [ann["start_pos"], ann["end_pos"]],
        "anchor_valid": bool(ann["anchor_valid"]),
        "kind": ann["kind"],
    }


def searchable_text(evidence: dict, instruction: str) -> str:
    values = [
        instruction,
        *(evidence.get(key) for key in ("instruction", "instruction_before", "instruction_after", "note")),
    ]
    title = evidence.get("title")
    values.extend(title.values() if isinstance(title, dict) else [title])
    for change in evidence.get("changes", ()):
        values.extend((change["before"], change["after"]))
    return "\n".join(value for value in values if isinstance(value, str) and value)


@dataclass
class Item:
    action: str
    detail: dict
    annotation_id: str | None = None
    proposal_item_id: int | None = None
    contributes: bool = False
    search_text: str = ""
    becomes_proposal: bool = False


@dataclass
class Action:
    action: str
    actor: Actor | None
    model: str | None = None
    model_source: str | None = None
    snapshot_id: str | None = None
    items: list[Item] = field(default_factory=list)
    request_fingerprint: str | None = None
    llm_call_id: int | None = None

    def append(self, db, before, after, now) -> None:
        if self.actor is None or (not self.items and self.snapshot_id is None):
            return
        if not self.items and self.snapshot_id:
            self.items.append(Item(self.action, {"snapshot_id": self.snapshot_id}))
        event_id = db.execute(
            "INSERT INTO doc_revision_events(doc_id,action,actor_kind,actor_id,actor_label,model,model_source,"
            "created_at,content_before,content_after,sync_before,sync_after,snapshot_id,request_fingerprint,llm_call_id)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                after["id"],
                self.action,
                self.actor.kind,
                self.actor.id,
                self.actor.label,
                self.model,
                self.model_source,
                now,
                before["content_revision"] if before else None,
                after["content_revision"],
                before["sync_version"] if before else None,
                after["sync_version"],
                self.snapshot_id,
                self.request_fingerprint,
                self.llm_call_id,
            ),
        ).lastrowid
        for item in self.items:
            item_id = db.execute(
                "INSERT INTO doc_revision_items(event_id,annotation_id,proposal_item_id,action,contributes,"
                "detail_json,search_text) VALUES(?,?,?,?,?,?,?)",
                (
                    event_id,
                    item.annotation_id,
                    item.proposal_item_id,
                    item.action,
                    item.contributes,
                    json.dumps(item.detail, ensure_ascii=False),
                    searchable_text(item.detail, item.search_text),
                ),
            ).lastrowid
            if item.becomes_proposal:
                db.execute(
                    "UPDATE doc_annotations SET proposal_event_item_id=?,proposal_origin_verified=1"
                    " WHERE doc_id=? AND id=?",
                    (item_id, after["id"], item.annotation_id),
                )


def _public_event(row):
    item = dict(row)
    item.pop("request_fingerprint", None)
    return item


def processed_count(db, doc_id):
    return db.execute(
        "SELECT coalesce(sum((SELECT max(1,count(*)) FROM doc_revision_items i WHERE i.event_id=e.id)),0)"
        " FROM doc_revision_events e WHERE doc_id=? AND e.action NOT IN ('create','propose','comment')",
        (doc_id,),
    ).fetchone()[0]


def paragraph_events(db, doc_id, annotation_id):
    """Follow a current paragraph backwards while each stored edit can be reversed."""
    row = db.execute(
        "SELECT d.content_md,a.start_pos,a.end_pos,a.anchor_valid,a.kind FROM docs d"
        " JOIN doc_annotations a ON a.doc_id=d.id WHERE d.id=? AND a.id=?",
        (doc_id, annotation_id),
    ).fetchone()
    if row is None or not row["anchor_valid"] or row["kind"] == "full_doc":
        return [], False
    text = row["content_md"]
    paragraph_break = re.compile(r"\n[ \t]*\n")
    left, right = 0, len(text)
    for match in paragraph_break.finditer(text):
        if match.end() <= row["start_pos"]:
            left = match.end()
        elif match.start() >= row["end_pos"]:
            right = match.start()
            break
    if not text[left:right] or text.find(text[left:right]) != text.rfind(text[left:right]):
        return [], False
    rows = db.execute(
        "SELECT e.id, CASE WHEN length(CAST(i.detail_json AS BLOB))<=262144 THEN i.detail_json END AS detail_json,"
        " i.contributes"
        " FROM doc_revision_events e JOIN doc_revision_items i ON e.id=i.event_id"
        " WHERE e.doc_id=? ORDER BY e.id DESC,i.id DESC LIMIT 501",
        (doc_id,),
    )
    matches = set()
    bytes_read = 0
    for index, item in enumerate(rows):
        if index == 500 or item["detail_json"] is None:
            return sorted(matches), False
        bytes_read += len(item["detail_json"].encode())
        if bytes_read > 1_048_576:
            return sorted(matches), False
        data = json.loads(item["detail_json"])
        if not item["contributes"]:
            bounds = data.get("range")
            if (
                data.get("anchor_valid") is True
                and bounds
                and data.get("kind") != "full_doc"
                and left <= bounds[0] <= bounds[1] <= right
            ):
                matches.add(item["id"])
            continue
        edits = data.get("changes", [])
        selected = text[left:right]
        latest = text
        latest_left, latest_right = left, right
        touched = False
        for edit in reversed(edits):
            start, end = edit["after_range"]
            old = edit["before"]
            if text[start:end] != edit["after"]:
                return sorted(matches), False
            if end <= left and not (start == end == left):
                delta = len(old) - (end - start)
                left += delta
                right += delta
            elif start < right:
                if start < left or end > right:
                    return sorted(matches), False
                touched = True
                right += len(old) - (end - start)
            text = text[:start] + old + text[end:]
        paragraph = text[left:right]
        if (
            not paragraph
            or text.find(paragraph) != text.rfind(paragraph)
            or (
                paragraph != selected
                and (
                    paragraph_break.search(paragraph)
                    or text.find(selected, 0, left) >= 0
                    or text.find(selected, right) >= 0
                    or latest.find(paragraph, 0, latest_left) >= 0
                    or latest.find(paragraph, latest_right) >= 0
                )
            )
        ):
            return sorted(matches), False
        if touched:
            matches.add(item["id"])
    return sorted(matches), True


def list_events(db, doc_id, before, limit, action, actor, since, until, query, annotation_id, processed, newer) -> dict:
    clauses = ["e.doc_id=?"]
    params = [doc_id]
    for clause, value in (
        ("e.created_at>=?", since),
        ("e.created_at<?", until),
    ):
        if value is not None:
            clauses.append(clause)
            params.append(value)
    if action:
        actions = action.split(",")
        placeholders = ",".join("?" for _ in actions)
        clauses.append(
            f"(e.action IN ({placeholders}) OR EXISTS (SELECT 1 FROM doc_revision_items i"
            f" WHERE i.event_id=e.id AND i.action IN ({placeholders})))"
        )
        params.extend(actions * 2)
    if actor:
        clauses.append(
            "(instr(lower(coalesce(e.actor_label,'')), lower(?))>0 OR EXISTS"
            " (SELECT 1 FROM doc_revision_items i JOIN doc_revision_items p ON p.id=i.proposal_item_id"
            " JOIN doc_revision_events origin ON origin.id=p.event_id AND origin.doc_id=e.doc_id"
            " WHERE i.event_id=e.id AND instr(lower(coalesce(origin.actor_label,'')), lower(?))>0)"
            " OR (e.action='handoff_decide' AND EXISTS (SELECT 1 FROM doc_revision_items i"
            " WHERE i.event_id=e.id AND instr(lower(coalesce(json_extract(i.detail_json,'$.handoff_assistant'),'')),"
            " lower(?))>0)))"
        )
        params.extend([actor, actor, actor])
    if query:
        clauses.append(
            "EXISTS (SELECT 1 FROM doc_revision_items i WHERE i.event_id=e.id"
            " AND instr(lower(i.search_text),lower(?))>0)"
        )
        params.append(query)
    if annotation_id:
        linked, complete_trace = paragraph_events(db, doc_id, annotation_id)
        direct = "EXISTS (SELECT 1 FROM doc_revision_items i WHERE i.event_id=e.id AND i.annotation_id=?)"
        if linked:
            clauses.append("(" + direct + " OR e.id IN (" + ",".join("?" for _ in linked) + "))")
        else:
            clauses.append(direct)
        params.append(annotation_id)
        params.extend(linked)
    else:
        complete_trace = None
    if processed:
        clauses.append("e.action NOT IN ('create','propose','comment')")
    where = " WHERE " + " AND ".join(clauses)
    counts = db.execute(
        "SELECT count(*) AS record_count, coalesce(sum((SELECT max(1,count(*))"
        " FROM doc_revision_items i WHERE i.event_id=e.id)),0) AS item_count"
        " FROM doc_revision_events e" + where,
        params,
    ).fetchone()
    if before is not None:
        where += " AND e.id<?"
        params.append(before)
    if newer is not None:
        where += " AND e.id>?"
        params.append(newer)
    order = " ORDER BY e.id ASC LIMIT ?" if newer is not None else " ORDER BY e.id DESC LIMIT ?"
    rows = db.execute(
        "SELECT e.*, (SELECT count(*) FROM doc_revision_items i WHERE i.event_id=e.id) AS item_count"
        " FROM doc_revision_events e" + where + order,
        (*params, limit + 1),
    ).fetchall()
    return {
        **dict(counts),
        "complete_trace": complete_trace,
        "items": [_public_event(row) for row in rows[:limit]],
        "next_before": rows[limit - 1]["id"] if newer is None and len(rows) > limit else None,
        "next_newer": rows[limit - 1]["id"] if newer is not None and len(rows) > limit else None,
    }


def get_event(db, doc_id, event_id, after, limit) -> dict:
    event = db.execute("SELECT * FROM doc_revision_events WHERE doc_id=? AND id=?", (doc_id, event_id)).fetchone()
    if event is None:
        raise not_found()
    rows = db.execute(
        "SELECT i.id,i.annotation_id,i.action,i.contributes,i.detail_json,i.proposal_item_id,"
        " pe.id AS proposal_event_id,pe.actor_kind AS proposer_kind,pe.actor_id AS proposer_id,"
        " pe.actor_label AS proposer_label,pe.model AS proposal_model,pe.model_source AS proposal_model_source,"
        " pe.created_at AS proposed_at"
        " FROM doc_revision_items i"
        " LEFT JOIN doc_revision_items p ON p.id=i.proposal_item_id"
        " LEFT JOIN doc_revision_events pe ON pe.id=p.event_id AND pe.doc_id=?"
        " WHERE i.event_id=? AND i.id>? ORDER BY i.id LIMIT ?",
        (doc_id, event_id, after, limit + 1),
    ).fetchall()
    items = []
    for row in rows[:limit]:
        item = dict(row)
        item["detail"] = json.loads(item.pop("detail_json"))
        item["contributes"] = bool(item["contributes"])
        items.append(item)
    return {
        "event": _public_event(event),
        "items": items,
        "next_after": rows[limit - 1]["id"] if len(rows) > limit else None,
    }

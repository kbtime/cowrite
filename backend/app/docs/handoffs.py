"""Document-scoped, manually authorized handoff transactions."""

from __future__ import annotations

import hmac
import json
import secrets
from contextlib import contextmanager

from app.config import ISOLATED_MODELS
from app.core.mark_semantics import resolve_mark_semantics_map
from app.core.security import sha256_hex
from app.docs import document, service
from app.docs import revision_history as history
from app.errors import ApiError, not_found

ACTIVE = {"waiting", "claimed"}
TARGET_COLUMNS = "id,device,assistant,session,paired_at,channel,runner"
# The pinned revision covers the body. Check anchor metadata without loading
# Markdown for every row in the document list.
ROUND_CURRENT = """
    d.status <> 'finalized' AND d.content_revision = h.guard_revision
    AND NOT EXISTS (
        SELECT 1 FROM json_each(h.anchors_json) anchor
        LEFT JOIN doc_annotations a ON a.doc_id=h.doc_id AND a.id=json_extract(anchor.value,'$.annotation_id')
        LEFT JOIN handoff_results r
          ON r.handoff_id=h.id AND r.annotation_id=json_extract(anchor.value,'$.annotation_id')
        WHERE r.decision IS NULL AND (
            a.id IS NULL OR a.version <> json_extract(anchor.value,'$.version') OR a.anchor_valid <> 1
            OR a.status <> 'open' OR a.quote_text <> json_extract(anchor.value,'$.quote')
        )
    )
"""


@contextmanager
def write(db):
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield


def conflict(code="handoff_inactive"):
    return ApiError(409, code, "交接状态已变化，请刷新后重试")


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def target_public(row):
    fields = {key: row[key] for key in TARGET_COLUMNS.split(",")}
    if row["channel"] == "orca":
        fields.update(session=None, consent=True)
    if row["runner"] is None:
        fields.pop("runner")
    else:
        fields["model"] = ISOLATED_MODELS[row["runner"]]
    return fields


def recipient_binding(row):
    fields = {key: row[key] for key in ("id", "channel", "device", "assistant")}
    if row["runner"] is not None:
        fields.update(runner=row["runner"], model=ISOLATED_MODELS[row["runner"]])
    return fields


def targets(db, user, *, orca_allowed=False, isolated_runners=()):
    return [
        target_public(row)
        for row in db.execute(
            f"SELECT {TARGET_COLUMNS} FROM handoff_targets WHERE owner_id=? AND revoked_at IS NULL ORDER BY id",
            (user.id,),
        )
        if row["runner"] in isolated_runners or (row["runner"] is None and (row["channel"] == "manual" or orca_allowed))
    ]


def require_channel(channel, orca_allowed):
    if channel == "orca" and not orca_allowed:
        raise ApiError(403, "orca_test_disabled", "Orca 仅供显式启用的本机合成测试")


def require_runner(runner, isolated_runners):
    if runner not in isolated_runners:
        raise ApiError(403, "isolated_runner_disabled", "此本机隔离处理端未开启")


def require_target_channel(channel, runner, orca_allowed, isolated_runners):
    if runner is not None:
        require_runner(runner, isolated_runners)
    else:
        require_channel(channel, orca_allowed)


def require_round_binding(row, recipient, consent):
    runner = recipient["runner"]
    if runner is None:
        if consent is not None:
            raise conflict("handoff_recipient_changed")
        return
    if (
        json.loads(row["packet_json"]).get("recipient") != recipient_binding(recipient)
        or consent is None
        or (consent.target_id, consent.runner, consent.model) != (recipient["id"], runner, ISOLATED_MODELS[runner])
    ):
        raise conflict("handoff_isolated_consent_required")


def credential_prefix(channel, runner, *, lease=False):
    if runner is not None:
        return "hli_" if lease else "hbi_"
    if channel == "orca":
        return "hlo_" if lease else "hbo_"
    return "hls_" if lease else "hbt_"


def pair(db, user, body, *, orca_allowed=False, isolated_runners=()):
    require_target_channel(body.channel, body.runner, orca_allowed, isolated_runners)
    target_id = service.uid("target_")
    credential = credential_prefix(body.channel, body.runner) + secrets.token_urlsafe(32)
    session = body.session or ""
    with write(db):
        if db.execute(
            "SELECT 1 FROM handoff_targets WHERE owner_id=? AND device=? AND assistant=? AND session=?"
            " AND channel=? AND runner IS ? AND revoked_at IS NULL",
            (user.id, body.device, body.assistant, session, body.channel, body.runner),
        ).fetchone():
            raise conflict("handoff_target_already_exists")
        db.execute(
            "INSERT INTO handoff_targets(id,owner_id,device,assistant,session,credential_hash,channel,runner)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (
                target_id,
                user.id,
                body.device,
                body.assistant,
                session,
                sha256_hex(credential),
                body.channel,
                body.runner,
            ),
        )
    return {"id": target_id, "credential": credential}


def revoke(db, clock, user, target_id):
    with write(db):
        target(db, target_id, user.id)
        db.execute("UPDATE handoff_targets SET revoked_at=? WHERE id=?", (clock.now_iso(), target_id))
        db.execute(
            "UPDATE handoffs SET state='cancelled',cancelled_at=?,cancelled_by=?"
            " WHERE target_id=? AND state IN ('preview','waiting','claimed')",
            (clock.now_iso(), user.id, target_id),
        )


def target(db, target_id, owner_id):
    row = db.execute(
        "SELECT * FROM handoff_targets WHERE id=? AND owner_id=? AND revoked_at IS NULL", (target_id, owner_id)
    ).fetchone()
    if row is None:
        raise not_found("交接目标不存在")
    return row


def round_row(db, handoff_id):
    row = db.execute("SELECT * FROM handoffs WHERE id=?", (handoff_id,)).fetchone()
    if row is None:
        raise not_found("交接不存在")
    return row


def owner_round(db, handoff_id, user):
    row = round_row(db, handoff_id)
    if row["author_id"] != user.id:
        raise not_found("交接不存在")
    return row


def require_target_account(db, row, auth_mode):
    if row is not None:
        owner = row["owner_id"]
        if (auth_mode == "local" and owner == 0) or (
            auth_mode == "password"
            and db.execute("SELECT 1 FROM users WHERE id=? AND role='admin' AND is_active=1", (owner,)).fetchone()
        ):
            return row
    raise ApiError(401, "invalid_handoff_credential", "交接凭据无效")


def bridge_target(db, credential, auth_mode):
    row = db.execute(
        "SELECT * FROM handoff_targets WHERE credential_hash=? AND revoked_at IS NULL", (sha256_hex(credential),)
    ).fetchone()
    recipient = require_target_account(db, row, auth_mode)
    if not credential.startswith(credential_prefix(recipient["channel"], recipient["runner"])):
        raise ApiError(401, "invalid_handoff_credential", "交接凭据无效")
    return recipient


def bridge_round(db, handoff_id, credential, auth_mode):
    recipient = bridge_target(db, credential, auth_mode)
    row = round_row(db, handoff_id)
    if row["target_id"] != recipient["id"] or row["author_id"] != recipient["owner_id"]:
        raise not_found("交接不存在")
    require_pinned_recipient(row, recipient)
    return row


def require_pinned_recipient(row, recipient):
    if recipient["runner"] is not None and (
        not recipient["paired_at"] or json.loads(row["packet_json"]).get("recipient") != recipient_binding(recipient)
    ):
        raise conflict("handoff_recipient_changed")


def lease_round(db, handoff_id, credential, auth_mode):
    row = db.execute(
        "SELECT * FROM handoffs WHERE id=? AND lease_hash=?", (handoff_id, sha256_hex(credential))
    ).fetchone()
    if row is None:
        raise ApiError(401, "invalid_handoff_credential", "交接凭据无效")
    recipient = require_target_account(db, target(db, row["target_id"], row["author_id"]), auth_mode)
    if not credential.startswith(credential_prefix(recipient["channel"], recipient["runner"], lease=True)):
        raise ApiError(401, "invalid_handoff_credential", "交接凭据无效")
    require_pinned_recipient(row, recipient)
    return row


def current_anchor(db, doc, old):
    ann = db.execute(
        "SELECT * FROM doc_annotations WHERE doc_id=? AND id=?", (doc["id"], old["annotation_id"])
    ).fetchone()
    if (
        ann is None
        or ann["version"] != old["version"]
        or not ann["anchor_valid"]
        or ann["status"] != "open"
        or ann["quote_text"] != old["quote"]
        or doc["content_md"][ann["start_pos"] : ann["end_pos"]] != old["quote"]
    ):
        return None
    return ann


def is_current(db, row):
    result = db.execute(
        f"SELECT ({ROUND_CURRENT}) FROM handoffs h JOIN docs d ON d.id=h.doc_id WHERE h.id=?", (row["id"],)
    ).fetchone()
    return bool(result and result[0])


def round_state(row, now, current):
    state = row["state"]
    if state in ACTIVE | {"preview"} and row["expires_at"] <= now:
        return "expired"
    if state in ACTIVE | {"returned"} and not current:
        return "stale"
    return state


def validate_suggestion(anchor, text):
    valid = text == "" if anchor["kind"] == "delete" else bool(text.strip()) and text != anchor["quote"]
    if not valid:
        raise ApiError(422, "handoff_result_text", "请按批注类型提交建议")


def snapshot_packet(db, doc, annotation_ids, instruction):
    if len(set(annotation_ids)) != len(annotation_ids):
        raise ApiError(422, "duplicate_annotation", "批注不能重复")
    tree = json.loads(doc["doc_json"]) if doc["doc_json"] else None
    marks = document.semantic_marks(tree, doc["content_md"])
    semantics = resolve_mark_semantics_map(db)
    items = []
    anchors = []
    ranges = []
    for ann_id in annotation_ids:
        ann = service.get_annotation(db, doc["id"], ann_id)
        anchor = {"annotation_id": ann_id, "version": ann["version"], "quote": ann["quote_text"], "kind": ann["kind"]}
        if ann["kind"] == "full_doc" or not current_anchor(db, doc, anchor):
            raise conflict("handoff_annotation_changed")
        start, end = ann["start_pos"], ann["end_pos"]
        ranges.append((start, end))
        if end > start and start == 0 and end == len(doc["content_md"]):
            raise ApiError(422, "handoff_full_document", "请选择小于全文的批注范围")
        anchors.append(anchor)
        items.append(
            {
                **anchor,
                "instruction": ann["instruction"],
                "mark_instructions": list(
                    dict.fromkeys(
                        semantics[mark["type"]]["instruction"]
                        for mark in marks
                        if mark["type"] in semantics
                        and mark["start"] is not None
                        and mark["end"] is not None
                        and mark["start"] < end
                        and mark["end"] > start
                        and semantics[mark["type"]].get("instruction")
                    )
                ),
            }
        )
    if len(encoded(items).encode()) > 131072:
        raise ApiError(422, "handoff_too_large", "交接材料过长，请缩小范围")
    # Even separate selected ranges must not reconstruct a complete document.
    covered = 0
    for start, end in sorted(ranges):
        if start > covered:
            break
        covered = max(covered, end)
    if covered and covered == len(doc["content_md"]):
        raise ApiError(422, "handoff_full_document", "请选择小于全文的批注范围")
    return anchors, {
        "doc_id": doc["id"],
        "content_revision": doc["content_revision"],
        "instruction": instruction,
        "items": items,
    }


def create_round(db, clock, user, doc, recipient, anchors, packet, *, parent_id=None, reply_to=None):
    handoff_id = service.uid("handoff_")
    now = clock.now_iso()
    if recipient["channel"] == "orca":
        packet = packet | {"recipient": recipient_binding(recipient)}
    db.execute(
        "INSERT INTO handoffs(id,doc_id,target_id,author_id,author_label,content_revision,guard_revision,"
        "anchors_json,packet_json,state,parent_id,reply_to,created_at,expires_at,confirmed_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            handoff_id,
            doc["id"],
            recipient["id"],
            user.id,
            user.display_name,
            doc["content_revision"],
            doc["content_revision"],
            encoded(anchors),
            encoded(packet),
            "waiting" if parent_id else "preview",
            parent_id,
            reply_to,
            now,
            clock.after_days(1) if parent_id else clock.after_seconds(900),
            now if parent_id else None,
        ),
    )
    return public(db, clock, round_row(db, handoff_id))


def expire_active(db, clock, doc_id):
    db.execute(
        "UPDATE handoffs SET state='expired' WHERE doc_id=? AND state IN ('waiting','claimed') AND expires_at<=?",
        (doc_id, clock.now_iso()),
    )


def preview(db, clock, user, doc_id, body, *, orca_allowed=False, isolated_runners=()):
    with write(db):
        doc = service.get(db, doc_id)
        recipient = target(db, body.target_id, user.id)
        require_target_channel(recipient["channel"], recipient["runner"], orca_allowed, isolated_runners)
        if doc["status"] == "finalized" or not recipient["paired_at"]:
            raise conflict("handoff_unavailable")
        anchors, packet = snapshot_packet(db, doc, body.annotation_ids, body.instruction)
        return create_round(db, clock, user, doc, recipient, anchors, packet)


def confirm(db, clock, user, handoff_id, replaces=None, *, consent=None, orca_allowed=False, isolated_runners=()):
    with write(db):
        row = owner_round(db, handoff_id, user)
        pinned = json.loads(row["packet_json"]).get("recipient")
        if pinned and pinned.get("runner") is not None:
            recipient = target(db, row["target_id"], user.id)
            require_target_channel(recipient["channel"], recipient["runner"], orca_allowed, isolated_runners)
            require_round_binding(row, recipient, consent)
        elif pinned:
            require_channel("orca", orca_allowed)
        if row["confirmed_at"] is not None:
            return public(db, clock, row)
        target(db, row["target_id"], user.id)
        if row["state"] != "preview" or row["expires_at"] <= clock.now_iso() or not is_current(db, row):
            raise conflict("handoff_preview_stale")
        expire_active(db, clock, row["doc_id"])
        if replaces is not None:
            old = owner_round(db, replaces, user)
            if old["doc_id"] != row["doc_id"] or old["parent_id"] is not None or old["state"] == "preview":
                raise conflict("handoff_invalid_replacement")
            if old["state"] in ACTIVE:
                cancel_row(db, clock, user, old)
            elif old["state"] == "returned":
                db.execute(
                    "UPDATE handoffs SET state='stale',cancelled_at=?,cancelled_by=? WHERE id=?",
                    (clock.now_iso(), user.id, old["id"]),
                )
            db.execute(
                "UPDATE handoffs SET state='cancelled',cancelled_at=?,cancelled_by=?"
                " WHERE parent_id=? AND state IN ('waiting','claimed')",
                (clock.now_iso(), user.id, old["id"]),
            )
        if db.execute(
            "SELECT 1 FROM handoffs WHERE doc_id=? AND parent_id IS NULL AND state IN ('waiting','claimed')",
            (row["doc_id"],),
        ).fetchone():
            raise conflict("handoff_already_active")
        db.execute(
            "UPDATE handoffs SET state='waiting',confirmed_at=?,expires_at=? WHERE id=?",
            (clock.now_iso(), clock.after_days(1), handoff_id),
        )
        return public(db, clock, round_row(db, handoff_id))


def cancel_row(db, clock, user, row):
    db.execute(
        "UPDATE handoffs SET state='cancelled',cancelled_at=?,cancelled_by=? WHERE id=?",
        (clock.now_iso(), user.id, row["id"]),
    )


def cancel(db, clock, user, handoff_id):
    with write(db):
        row = owner_round(db, handoff_id, user)
        if row["state"] in ACTIVE | {"preview"}:
            cancel_row(db, clock, user, row)
        elif row["state"] != "cancelled":
            raise conflict()
        return public(db, clock, round_row(db, handoff_id))


def inbox(db, clock, credential, auth_mode, *, pairing=None):
    with write(db):
        recipient = bridge_target(db, credential, auth_mode)
        if pairing is not None:
            if not credential.startswith("hbi_") or pairing.model_dump() != {
                key: value for key, value in recipient_binding(recipient).items() if key not in {"id", "channel"}
            }:
                raise conflict("handoff_recipient_changed")
        elif recipient["runner"] is not None and not recipient["paired_at"]:
            raise conflict("handoff_unavailable")
        if not recipient["paired_at"]:
            db.execute("UPDATE handoff_targets SET paired_at=? WHERE id=?", (clock.now_iso(), recipient["id"]))
        pending = db.execute(
            "SELECT * FROM handoffs WHERE target_id=? AND state='waiting' AND delivered_at IS NULL"
            " AND expires_at>? ORDER BY created_at,id LIMIT 25",
            (recipient["id"], clock.now_iso()),
        ).fetchall()
        ids = []
        for row in pending:
            if is_current(db, row):
                ids.append(row["id"])
            else:
                db.execute("UPDATE handoffs SET state='stale' WHERE id=?", (row["id"],))
        response = {"ids": ids}
        if recipient["channel"] == "orca":
            response["recipient"] = recipient_binding(recipient)
        return response


def ensure_active(clock, row):
    if row["state"] not in ACTIVE or row["expires_at"] <= clock.now_iso():
        raise conflict()


def delivered(db, clock, handoff_id, credential, auth_mode):
    with write(db):
        row = bridge_round(db, handoff_id, credential, auth_mode)
        ensure_active(clock, row)
        db.execute(
            "UPDATE handoffs SET delivered_at=coalesce(delivered_at,?) WHERE id=?", (clock.now_iso(), handoff_id)
        )
        return {"id": handoff_id}


def bridge_issue(db, clock, handoff_id, credential, auth_mode, issue):
    if not credential.startswith(("hbo_", "hbi_")):
        raise ApiError(403, "orca_credential_required", "仅限本机自动通道报告状态")
    with write(db):
        row = bridge_round(db, handoff_id, credential, auth_mode)
        ensure_active(clock, row)
        if issue == "return_unknown" and row["state"] != "claimed":
            raise conflict()
        db.execute("UPDATE handoffs SET bridge_issue=? WHERE id=?", (issue, handoff_id))
        return {"id": handoff_id}


def claim(db, clock, handoff_id, credential, claim_id, auth_mode):
    with write(db):
        row = bridge_round(db, handoff_id, credential, auth_mode)
        ensure_active(clock, row)
        if not is_current(db, row):
            raise conflict("handoff_preview_stale")
        if row["state"] == "claimed" and row["claim_id"] != claim_id:
            raise conflict("handoff_already_claimed")
        prefix = {"hbo_": "hlo_", "hbi_": "hli_", "hbt_": "hls_"}[credential[:4]]
        lease = prefix + hmac.digest(credential.encode(), encoded([handoff_id, claim_id]).encode(), "sha256").hex()
        if row["state"] == "waiting":
            db.execute(
                "UPDATE handoffs SET state='claimed',claimed_at=?,claim_id=?,lease_hash=?,expires_at=?,"
                " delivered_at=coalesce(delivered_at,?) WHERE id=?",
                (clock.now_iso(), claim_id, sha256_hex(lease), clock.after_seconds(1800), clock.now_iso(), handoff_id),
            )
        return {"id": handoff_id, "packet": json.loads(row["packet_json"]), "credential": lease}


def submit(db, clock, handoff_id, credential, body, auth_mode):
    with write(db):
        row = lease_round(db, handoff_id, credential, auth_mode)
        runner = json.loads(row["packet_json"]).get("recipient", {}).get("runner")
        if credential.startswith("hli_") and (runner is None or body.model != ISOLATED_MODELS.get(runner)):
            raise ApiError(422, "handoff_isolated_model_mismatch", "回稿模型须与确认的隔离模型一致")
        fingerprint = sha256_hex(encoded(body.model_dump()))
        if row["expires_at"] <= clock.now_iso() or row["cancelled_at"]:
            raise conflict()
        if row["state"] in {"returned", "stale"}:
            if row["submission_id"] == body.submission_id and row["submission_hash"] == fingerprint:
                return {"id": handoff_id, "state": row["state"]}
            raise conflict("handoff_already_submitted")
        if row["state"] != "claimed":
            raise conflict()
        anchors = json.loads(row["anchors_json"])
        ids = [item.annotation_id for item in body.items]
        if (
            row["doc_id"] != body.doc_id
            or len(set(ids)) != len(ids)
            or set(ids) != {a["annotation_id"] for a in anchors}
        ):
            raise ApiError(422, "handoff_result_scope", "回稿须与交接所选批注逐项对应")
        anchors_by_id = {item["annotation_id"]: item for item in anchors}
        for item in body.items:
            if item.kind == "suggestion":
                validate_suggestion(anchors_by_id[item.annotation_id], item.text)
            elif not item.text.strip():
                raise ApiError(422, "handoff_result_text", "请补充理由或问题")
        by_id = {item.annotation_id: item for item in body.items}
        for anchor in anchors:
            item = by_id[anchor["annotation_id"]]
            db.execute(
                "INSERT INTO handoff_results(id,handoff_id,annotation_id,kind,text) VALUES(?,?,?,?,?)",
                (service.uid("result_"), handoff_id, item.annotation_id, item.kind, item.text),
            )
        state = "returned" if is_current(db, row) else "stale"
        db.execute(
            "UPDATE handoffs SET state=?,submitted_at=?,submission_id=?,submission_hash=?,model=?,bridge_issue=NULL"
            " WHERE id=?",
            (state, clock.now_iso(), body.submission_id, fingerprint, body.model, handoff_id),
        )
        return {"id": handoff_id, "state": state}


def public(db, clock, row):
    current = row["state"] not in ACTIVE | {"returned"} or is_current(db, row)
    state = round_state(row, clock.now_iso(), current)
    recipient = db.execute("SELECT * FROM handoff_targets WHERE id=?", (row["target_id"],)).fetchone()
    items = [
        {
            key: item[key]
            for key in ("id", "annotation_id", "kind", "text", "decision", "decided_at", "decided_by", "decider_label")
        }
        for item in db.execute("SELECT * FROM handoff_results WHERE handoff_id=? ORDER BY rowid", (row["id"],))
    ]
    return (
        {
            key: row[key]
            for key in (
                "id",
                "doc_id",
                "parent_id",
                "reply_to",
                "created_at",
                "confirmed_at",
                "delivered_at",
                "claimed_at",
                "submitted_at",
                "cancelled_at",
                "cancelled_by",
                "content_revision",
                "author_id",
                "author_label",
            )
        }
        | {
            "state": state,
            "stale": state == "stale",
            "target": target_public(recipient),
            "packet": json.loads(row["packet_json"]),
            "anchors": json.loads(row["anchors_json"]),
            "items": items,
            "model": row["model"],
            "model_source": "declared" if row["model"] else None,
            "cost": None,
        }
        | ({"bridge_issue": row["bridge_issue"]} if recipient["channel"] == "orca" else {})
    )


def list_rounds(db, clock, user, doc_id):
    service.get(db, doc_id)
    return {
        "items": [
            public(db, clock, row)
            for row in db.execute(
                "SELECT * FROM handoffs WHERE doc_id=? AND author_id=? AND confirmed_at IS NOT NULL"
                " ORDER BY rowid DESC",
                (doc_id, user.id),
            )
        ]
    }


def reply(db, clock, user, handoff_id, body, *, orca_allowed=False, isolated_runners=()):
    with write(db):
        row = owner_round(db, handoff_id, user)
        question = db.execute(
            "SELECT * FROM handoff_results WHERE handoff_id=? AND annotation_id=? AND kind='question'"
            " AND decision IS NULL",
            (handoff_id, body.annotation_id),
        ).fetchone()
        if row["state"] != "returned" or question is None or not is_current(db, row):
            raise conflict("handoff_question_stale")
        doc = service.get(db, row["doc_id"])
        expire_active(db, clock, doc["id"])
        if db.execute(
            "SELECT 1 FROM handoffs WHERE parent_id=? AND reply_to=? AND state IN ('waiting','claimed','returned')",
            (handoff_id, question["id"]),
        ).fetchone():
            raise conflict("handoff_reply_exists")
        recipient = target(db, row["target_id"], user.id)
        require_target_channel(recipient["channel"], recipient["runner"], orca_allowed, isolated_runners)
        require_round_binding(row, recipient, body.isolated)
        anchor = next(a for a in json.loads(row["anchors_json"]) if a["annotation_id"] == body.annotation_id)
        ann = current_anchor(db, doc, anchor)
        packet = {
            "doc_id": doc["id"],
            "content_revision": doc["content_revision"],
            "items": [
                {
                    "annotation_id": body.annotation_id,
                    "kind": ann["kind"],
                    "question": question["text"],
                    "reply": body.text,
                }
            ],
        }
        return create_round(
            db, clock, user, doc, recipient, [anchor], packet, parent_id=handoff_id, reply_to=question["id"]
        )


def decide(db, clock, user, handoff_id, body):
    # The service edit transaction owns both the Markdown change and the receipt.
    initial = owner_round(db, handoff_id, user)
    actor = history.Actor.from_user(user)
    event = history.Action("handoff_decide", actor)
    control = {"bumps_content": False, "bumps_sync": False}
    with service.edit(
        db, initial["doc_id"], None, clock, bumps_content=False, control=control, history_action=event
    ) as doc:
        row = owner_round(db, handoff_id, user)
        if row["state"] not in {"returned", "stale"}:
            raise conflict()
        results = {
            item["id"]: item for item in db.execute("SELECT * FROM handoff_results WHERE handoff_id=?", (handoff_id,))
        }
        decisions = {item.id: item.action for item in body.items}
        if len(decisions) != len(body.items) or not decisions.keys() <= results.keys():
            raise ApiError(422, "handoff_decision_scope", "只可处理本轮回稿")
        pending = []
        for result_id, action in decisions.items():
            item = results[result_id]
            if item["decision"] == action:
                continue
            if item["decision"] is not None or (action == "accept" and item["kind"] != "suggestion"):
                raise conflict("handoff_decision_conflict")
            pending.append((item, action))
        accepts = any(action == "accept" for _, action in pending)
        if accepts:
            if row["state"] != "returned" or not is_current(db, row):
                raise conflict("handoff_stale")
            event.snapshot_id = service.snapshot(db, doc, "before_batch_accept", clock)
        anchors = {item["annotation_id"]: item for item in json.loads(row["anchors_json"])}
        now = clock.now_iso()
        recipient = db.execute("SELECT assistant FROM handoff_targets WHERE id=?", (row["target_id"],)).fetchone()
        for item, action in pending:
            ann_id = item["annotation_id"]
            evidence = {
                "handoff_id": handoff_id,
                "handoff_result_id": item["id"],
                "handoff_assistant": recipient["assistant"],
                "handoff_submitted_at": row["submitted_at"],
                "handoff_declared_model": row["model"],
            }
            if action == "accept":
                validate_suggestion(anchors[ann_id], item["text"])
                fresh = service.get(db, row["doc_id"])
                if current_anchor(db, fresh, anchors[ann_id]) is None:
                    raise conflict("handoff_stale")
                db.execute(
                    "UPDATE doc_annotations SET status='proposed',proposal_text=?,proposal_note=NULL,"
                    "proposal_model=?,proposal_revision=?,proposal_origin_verified=1"
                    " WHERE id=? AND doc_id=?",
                    (item["text"], row["model"], doc["content_revision"], ann_id, row["doc_id"]),
                )
                ann = service.get_annotation(db, row["doc_id"], ann_id)
                decision_item = service.apply_annotation(db, row["doc_id"], ann, action, clock)
                decision_item.detail.update(evidence)
                # Keep the returned text in handoff_results. General snapshot undo
                # must never reopen a handoff result as an ordinary proposal.
                db.execute(
                    "UPDATE doc_annotations SET proposal_text=NULL,proposal_model=NULL,proposal_revision=NULL,"
                    "proposal_event_item_id=NULL WHERE id=? AND doc_id=?",
                    (ann_id, row["doc_id"]),
                )
            else:
                ann = current_anchor(db, doc, anchors[ann_id])
                if ann is not None:
                    evidence.update(history.proposal_range(ann))
                decision_item = history.Item("reject", evidence, ann_id)
                if item["kind"] == "question":
                    db.execute(
                        "UPDATE handoffs SET state='cancelled',cancelled_at=?,cancelled_by=?"
                        " WHERE parent_id=? AND reply_to=? AND state IN ('waiting','claimed')",
                        (now, user.id, handoff_id, item["id"]),
                    )
            event.items.append(decision_item)
            db.execute(
                "UPDATE handoff_results SET decision=?,decided_at=?,decided_by=?,decider_label=? WHERE id=?",
                (action, now, user.id, user.display_name, item["id"]),
            )
        if accepts:
            # Only this transaction may advance the guard over its own reviewed changes.
            # Unresolved and remapped anchors still need to match their frozen versions.
            db.execute("UPDATE handoffs SET guard_revision=? WHERE id=?", (doc["content_revision"] + 1, handoff_id))
        control.update(bumps_content=accepts, bumps_sync=bool(pending))
    return public(db, clock, round_row(db, handoff_id))


def summary(db, clock, user):
    items = {}
    now = clock.now_iso()
    for row in db.execute(
        "SELECT h.id,h.doc_id,h.state,h.expires_at,h.delivered_at,h.bridge_issue,"
        f" ({ROUND_CURRENT}) AS is_current,"
        " EXISTS (SELECT 1 FROM handoff_results r WHERE r.handoff_id=h.id AND r.decision IS NULL) AS has_pending"
        " FROM handoffs h JOIN docs d ON d.id=h.doc_id"
        " WHERE h.author_id=? AND h.confirmed_at IS NOT NULL AND h.state<>'cancelled'"
        " AND (h.state IN ('waiting','claimed') OR has_pending)"
        " ORDER BY h.rowid DESC",
        (user.id,),
    ):
        state = round_state(row, now, row["is_current"])
        if state not in ACTIVE and not row["has_pending"]:
            continue
        entry = {"id": row["id"], "state": state, "delivered_at": row["delivered_at"]}
        if state in ACTIVE and row["bridge_issue"]:
            entry["bridge_issue"] = row["bridge_issue"]
        items.setdefault(row["doc_id"], entry)
    return {"items": items}

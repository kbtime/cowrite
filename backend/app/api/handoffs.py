"""Separate administrator, paired bridge, and single-round API boundaries."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header

from app.clock import Clock
from app.config import Settings
from app.deps import CurrentUser, get_clock, get_db, get_settings, require_admin_web
from app.docs import handoff_schemas as s
from app.docs import handoffs as h
from app.errors import ApiError

router = APIRouter(prefix="/api", tags=["handoffs"])
Admin = Annotated[CurrentUser, Depends(require_admin_web)]
Time = Annotated[Clock, Depends(get_clock)]
Config = Annotated[Settings, Depends(get_settings)]


def _credential(header, prefix):
    scheme, _, value = (header or "").partition(" ")
    if scheme.lower() != "bearer" or not value.startswith(prefix) or len(value) > 80 or not value.isascii():
        raise ApiError(401, "invalid_handoff_credential", "需要专用交接凭据")
    return value


def _bridge(authorization: Annotated[str | None, Header()] = None):
    return _credential(authorization, "hbt_")


def _lease(authorization: Annotated[str | None, Header()] = None):
    return _credential(authorization, "hls_")


Bridge = Annotated[str, Depends(_bridge)]
Lease = Annotated[str, Depends(_lease)]


@router.get("/handoffs/targets")
def list_targets(user: Admin, db=Depends(get_db)):
    return {"items": h.targets(db, user)}


@router.post("/handoffs/targets", status_code=201)
def pair(body: s.Target, user: Admin, db=Depends(get_db)):
    return h.pair(db, user, body)


@router.delete("/handoffs/targets/{target_id}", status_code=204)
def revoke(target_id: s.Identifier, user: Admin, clock: Time, db=Depends(get_db)):
    h.revoke(db, clock, user, target_id)


@router.get("/handoffs/summary")
def summary(user: Admin, clock: Time, db=Depends(get_db)):
    return h.summary(db, clock, user)


@router.get("/handoffs/inbox")
def inbox(credential: Bridge, clock: Time, config: Config, db=Depends(get_db)):
    return h.inbox(db, clock, credential, config.cowrite_auth_mode)


@router.post("/docs/{doc_id}/handoffs/preview", status_code=201)
def preview(doc_id: s.Identifier, body: s.Preview, user: Admin, clock: Time, db=Depends(get_db)):
    return h.preview(db, clock, user, doc_id, body)


@router.get("/docs/{doc_id}/handoffs")
def list_rounds(doc_id: s.Identifier, user: Admin, clock: Time, db=Depends(get_db)):
    return h.list_rounds(db, clock, user, doc_id)


@router.post("/handoffs/{handoff_id}/confirm")
def confirm(handoff_id: s.Identifier, body: s.Confirm, user: Admin, clock: Time, db=Depends(get_db)):
    return h.confirm(db, clock, user, handoff_id, body.replaces)


@router.post("/handoffs/{handoff_id}/cancel")
def cancel(handoff_id: s.Identifier, user: Admin, clock: Time, db=Depends(get_db)):
    return h.cancel(db, clock, user, handoff_id)


@router.post("/handoffs/{handoff_id}/delivered")
def delivered(handoff_id: s.Identifier, credential: Bridge, clock: Time, config: Config, db=Depends(get_db)):
    return h.delivered(db, clock, handoff_id, credential, config.cowrite_auth_mode)


@router.post("/handoffs/{handoff_id}/claim")
def claim(handoff_id: s.Identifier, body: s.Claim, credential: Bridge, clock: Time, config: Config, db=Depends(get_db)):
    return h.claim(db, clock, handoff_id, credential, body.claim_id, config.cowrite_auth_mode)


@router.post("/handoffs/{handoff_id}/result")
def submit(
    handoff_id: s.Identifier, body: s.Result, credential: Lease, clock: Time, config: Config, db=Depends(get_db)
):
    return h.submit(db, clock, handoff_id, credential, body, config.cowrite_auth_mode)


@router.post("/handoffs/{handoff_id}/decide")
def decide(handoff_id: s.Identifier, body: s.Decide, user: Admin, clock: Time, db=Depends(get_db)):
    return h.decide(db, clock, user, handoff_id, body)


@router.post("/handoffs/{handoff_id}/reply", status_code=201)
def reply(handoff_id: s.Identifier, body: s.Reply, user: Admin, clock: Time, db=Depends(get_db)):
    return h.reply(db, clock, user, handoff_id, body)

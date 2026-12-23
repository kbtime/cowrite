"""Separate administrator, paired bridge, and single-round API boundaries."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request

from app.clock import Clock
from app.config import ISOLATED_MODELS, Settings, is_loopback_host, parse_loopback_host_header
from app.core.security import sha256_hex
from app.deps import CurrentUser, get_clock, get_db, get_settings, require_admin_web
from app.docs import handoff_schemas as s
from app.docs import handoffs as h
from app.errors import ApiError

router = APIRouter(prefix="/api", tags=["handoffs"])
Admin = Annotated[CurrentUser, Depends(require_admin_web)]
Time = Annotated[Clock, Depends(get_clock)]
Config = Annotated[Settings, Depends(get_settings)]


def _local_channel_allowed(request: Request, config: Config) -> bool:
    return bool(
        config.cowrite_auth_mode == "password"
        and is_loopback_host(config.host)
        and not config.public_base_url
        and request.client is not None
        and is_loopback_host(request.client.host)
        and len(request.headers.getlist("host")) == 1
        and parse_loopback_host_header(request.headers.get("host")) is not None
        and not any(name == "forwarded" or name.startswith("x-forwarded-") for name in request.headers)
    )


LocalAllowed = Annotated[bool, Depends(_local_channel_allowed)]


def _orca_allowed(config: Config, local_allowed: LocalAllowed) -> bool:
    return local_allowed and config.cowrite_orca_test_enabled


def _isolated_runners(config: Config, local_allowed: LocalAllowed) -> frozenset[str]:
    return config.isolated_runners if local_allowed else frozenset()


IsolatedRunners = Annotated[frozenset[str], Depends(_isolated_runners)]
OrcaAllowed = Annotated[bool, Depends(_orca_allowed)]


def _credential(header, manual_prefix, orca_prefix, isolated_prefix, orca_allowed):
    scheme, _, value = (header or "").partition(" ")
    if (
        scheme.lower() != "bearer"
        or not value.startswith((manual_prefix, orca_prefix, isolated_prefix))
        or len(value) > 80
        or not value.isascii()
    ):
        raise ApiError(401, "invalid_handoff_credential", "需要专用交接凭据")
    if value.startswith(orca_prefix):
        h.require_channel("orca", orca_allowed)
    return value


def _bridge(
    orca_allowed: OrcaAllowed,
    isolated_runners: IsolatedRunners,
    config: Config,
    db=Depends(get_db),
    authorization: Annotated[str | None, Header()] = None,
):
    value = _credential(authorization, "hbt_", "hbo_", "hbi_", orca_allowed)
    if value.startswith("hbi_"):
        if not isolated_runners:
            h.require_runner(None, isolated_runners)
        recipient = h.bridge_target(db, value, config.cowrite_auth_mode)
        h.require_runner(recipient["runner"], isolated_runners)
    return value


def _lease(
    orca_allowed: OrcaAllowed,
    isolated_runners: IsolatedRunners,
    db=Depends(get_db),
    authorization: Annotated[str | None, Header()] = None,
):
    value = _credential(authorization, "hls_", "hlo_", "hli_", orca_allowed)
    if value.startswith("hli_"):
        if not isolated_runners:
            h.require_runner(None, isolated_runners)
        recipient = db.execute(
            "SELECT t.runner FROM handoffs h JOIN handoff_targets t ON t.id=h.target_id WHERE h.lease_hash=?",
            (sha256_hex(value),),
        ).fetchone()
        if recipient is None:
            raise ApiError(401, "invalid_handoff_credential", "交接凭据无效")
        h.require_runner(recipient["runner"], isolated_runners)
    return value


Bridge = Annotated[str, Depends(_bridge)]
Lease = Annotated[str, Depends(_lease)]


@router.get("/handoffs/targets")
def list_targets(user: Admin, orca_allowed: OrcaAllowed, isolated_runners: IsolatedRunners, db=Depends(get_db)):
    response = {"items": h.targets(db, user, orca_allowed=orca_allowed, isolated_runners=isolated_runners)}
    if isolated_runners:
        response["isolated_runners"] = {
            runner: model for runner, model in ISOLATED_MODELS.items() if runner in isolated_runners
        }
    if orca_allowed:
        response["orca_test_enabled"] = True
    return response


@router.post("/handoffs/targets", status_code=201)
def pair(body: s.Target, user: Admin, orca_allowed: OrcaAllowed, isolated_runners: IsolatedRunners, db=Depends(get_db)):
    return h.pair(db, user, body, orca_allowed=orca_allowed, isolated_runners=isolated_runners)


@router.delete("/handoffs/targets/{target_id}", status_code=204)
def revoke(target_id: s.Identifier, user: Admin, clock: Time, db=Depends(get_db)):
    h.revoke(db, clock, user, target_id)


@router.get("/handoffs/summary")
def summary(user: Admin, clock: Time, db=Depends(get_db)):
    return h.summary(db, clock, user)


@router.get("/handoffs/inbox")
def inbox(credential: Bridge, clock: Time, config: Config, db=Depends(get_db)):
    return h.inbox(db, clock, credential, config.cowrite_auth_mode)


@router.post("/handoffs/inbox")
def isolated_pair(body: s.IsolatedPair, credential: Bridge, clock: Time, config: Config, db=Depends(get_db)):
    return h.inbox(db, clock, credential, config.cowrite_auth_mode, pairing=body)


@router.post("/docs/{doc_id}/handoffs/preview", status_code=201)
def preview(
    doc_id: s.Identifier,
    body: s.Preview,
    user: Admin,
    clock: Time,
    orca_allowed: OrcaAllowed,
    isolated_runners: IsolatedRunners,
    db=Depends(get_db),
):
    return h.preview(db, clock, user, doc_id, body, orca_allowed=orca_allowed, isolated_runners=isolated_runners)


@router.get("/docs/{doc_id}/handoffs")
def list_rounds(doc_id: s.Identifier, user: Admin, clock: Time, db=Depends(get_db)):
    return h.list_rounds(db, clock, user, doc_id)


@router.post("/handoffs/{handoff_id}/confirm")
def confirm(
    handoff_id: s.Identifier,
    body: s.Confirm,
    user: Admin,
    clock: Time,
    orca_allowed: OrcaAllowed,
    isolated_runners: IsolatedRunners,
    db=Depends(get_db),
):
    return h.confirm(
        db,
        clock,
        user,
        handoff_id,
        body.replaces,
        consent=body.isolated,
        orca_allowed=orca_allowed,
        isolated_runners=isolated_runners,
    )


@router.post("/handoffs/{handoff_id}/cancel")
def cancel(handoff_id: s.Identifier, user: Admin, clock: Time, db=Depends(get_db)):
    return h.cancel(db, clock, user, handoff_id)


@router.post("/handoffs/{handoff_id}/delivered")
def delivered(handoff_id: s.Identifier, credential: Bridge, clock: Time, config: Config, db=Depends(get_db)):
    return h.delivered(db, clock, handoff_id, credential, config.cowrite_auth_mode)


@router.post("/handoffs/{handoff_id}/issue")
def bridge_issue(
    handoff_id: s.Identifier,
    body: s.BridgeIssue,
    credential: Bridge,
    clock: Time,
    config: Config,
    db=Depends(get_db),
):
    return h.bridge_issue(db, clock, handoff_id, credential, config.cowrite_auth_mode, body.issue)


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
def reply(
    handoff_id: s.Identifier,
    body: s.Reply,
    user: Admin,
    clock: Time,
    orca_allowed: OrcaAllowed,
    isolated_runners: IsolatedRunners,
    db=Depends(get_db),
):
    return h.reply(db, clock, user, handoff_id, body, orca_allowed=orca_allowed, isolated_runners=isolated_runners)

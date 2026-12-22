"""Per-attempt model telemetry. Requests, responses and credential values stay out of this store."""

from __future__ import annotations

import asyncio
import re
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from app.db import sqlite
from app.errors import ApiError


@dataclass
class Attempt:
    id: int
    route: object
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    amount: Decimal | None = None
    currency: str | None = None

    def capture(self, reply: dict) -> None:
        model = reply.get("model")
        if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9_.:/@+\-]{1,120}", model):
            self.model = model
        usage = reply.get("usage")
        if not isinstance(usage, dict):
            return
        for field, keys in (
            ("input_tokens", ("prompt_tokens", "input_tokens")),
            ("output_tokens", ("completion_tokens", "output_tokens")),
        ):
            for key in keys:
                value = usage.get(key)
                if type(value) is int and 0 <= value < 2**63:
                    setattr(self, field, value)
                    break
        charge = usage.get("cost")
        if isinstance(charge, dict):
            currency = charge.get("currency")
            if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
                return
            try:
                amount = Decimal(str(charge.get("amount")))
            except InvalidOperation:
                return
            if amount.is_finite() and 0 <= amount <= Decimal("1000000000") and amount.as_tuple().exponent >= -18:
                self.amount, self.currency = amount, currency

    def estimate(self):
        if self.input_tokens is None or self.output_tokens is None:
            return None
        if self.route.input_price is None or self.route.output_price is None or not self.route.currency:
            return None
        return (self.input_tokens * self.route.input_price + self.output_tokens * self.route.output_price) / 1_000_000


current_attempt: ContextVar[Attempt | None] = ContextVar("llm_attempt", default=None)


def capture_usage(reply):
    attempt = current_attempt.get()
    if attempt is not None and isinstance(reply, dict):
        attempt.capture(reply)


@contextmanager
def record(settings, clock, route):
    if not route.config.configured:
        raise ApiError(503, "llm_unconfigured", "所选模型尚未配置，请检查 AI 模型设置")
    db = sqlite.connect(settings.resolved_db_path)
    try:
        with db:
            call_id = db.execute(
                "INSERT INTO llm_calls(purpose,connection_id,connection_name,model_id,configured_model,"
                "one_time,started_at,status) VALUES(?,?,?,?,?,?,?,'running')",
                (
                    route.purpose,
                    route.connection_id,
                    route.connection_name,
                    route.model_id,
                    route.model,
                    route.one_time,
                    clock.now_iso(),
                ),
            ).lastrowid
        attempt = Attempt(call_id, route)
        token = current_attempt.set(attempt)
        status = "failed"
        try:
            yield attempt
            status = "succeeded"
        except (asyncio.CancelledError, GeneratorExit):
            status = "cancelled"
            raise
        finally:
            current_attempt.reset(token)
            estimate = attempt.estimate() if attempt.amount is None else None
            with db:
                db.execute(
                    "UPDATE llm_calls SET finished_at=?,status=?,reported_model=?,input_tokens=?,output_tokens=?,"
                    " billed_amount=?,billed_currency=?,estimated_amount=?,estimated_currency=? WHERE id=?",
                    (
                        clock.now_iso(),
                        status,
                        attempt.model,
                        attempt.input_tokens,
                        attempt.output_tokens,
                        str(attempt.amount) if attempt.amount is not None else None,
                        attempt.currency,
                        str(estimate) if estimate is not None else None,
                        route.currency if estimate is not None else None,
                        call_id,
                    ),
                )
    finally:
        db.close()


def listing(db, since, until, purpose, model, before, limit):
    parts = ["started_at>=?", "started_at<?"]
    params = [since, until]
    if purpose:
        parts.append("purpose=?")
        params.append(purpose)
    if model:
        parts.append("model_id=?")
        params.append(model)
    where = " AND ".join(parts)
    totals = {"calls": 0, "input_tokens": None, "output_tokens": None, "unknown_usage": 0, "unknown_cost": 0}
    costs = defaultdict(Decimal)
    for row in db.execute(
        "SELECT input_tokens,output_tokens,billed_amount,billed_currency,estimated_amount,estimated_currency"
        " FROM llm_calls WHERE " + where,
        params,
    ):
        totals["calls"] += 1
        for field in ("input_tokens", "output_tokens"):
            if row[field] is not None:
                totals[field] = (totals[field] or 0) + row[field]
        if row["input_tokens"] is None or row["output_tokens"] is None:
            totals["unknown_usage"] += 1
        if row["billed_amount"] is not None:
            costs[("actual", row["billed_currency"])] += Decimal(row["billed_amount"])
        elif row["estimated_amount"] is not None:
            costs[("estimated", row["estimated_currency"])] += Decimal(row["estimated_amount"])
        else:
            totals["unknown_cost"] += 1
    acceptance_where = " AND ".join("c." + part for part in parts)
    counts = db.execute(
        "SELECT count(*) AS submitted, coalesce(sum(EXISTS(SELECT 1 FROM doc_revision_items a"
        " WHERE a.proposal_item_id=p.id AND a.action IN ('accept','partial_accept') AND a.contributes=1"
        " AND coalesce(json_extract(a.detail_json,'$.proposal_match_verified'),1)=1)),0) AS accepted"
        " FROM llm_calls c JOIN doc_revision_events e ON e.llm_call_id=c.id"
        " JOIN doc_revision_items p ON p.event_id=e.id AND p.action='propose' WHERE " + acceptance_where,
        params,
    ).fetchone()
    if before is not None:
        where += " AND id<?"
        params.append(before)
    rows = db.execute("SELECT * FROM llm_calls WHERE " + where + " ORDER BY id DESC LIMIT ?", (*params, limit + 1))
    items = [dict(row) for row in rows]
    return {
        "items": items[:limit],
        "next_before": items[limit - 1]["id"] if len(items) > limit else None,
        "totals": totals,
        "costs": [
            {"kind": kind, "currency": currency, "amount": str(amount)}
            for (kind, currency), amount in sorted(costs.items())
        ],
        "acceptance": dict(counts),
    }

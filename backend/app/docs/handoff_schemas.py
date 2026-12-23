from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from app.config import IsolatedRunner
from app.docs.schemas import Input

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^[\w-]+$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Target(Input):
    device: Label
    assistant: Label
    session: Identifier | None = None
    channel: Literal["manual", "orca"] = "manual"
    consent: Literal[True] | None = None
    runner: IsolatedRunner | None = None

    @model_validator(mode="after")
    def validate_channel(self):
        if self.channel == "orca" and (self.session is not None or self.consent is not True):
            raise ValueError("Orca 本机测试要求同意每单新建对话并将所选材料交由模型处理")
        if self.channel == "manual" and (self.session is None or self.consent is not None or self.runner is not None):
            raise ValueError("手动通道要求指定会话")
        return self


class IsolatedPair(Input):
    device: Label
    assistant: Label
    runner: IsolatedRunner
    model: Label


class Preview(Input):
    target_id: Identifier
    annotation_ids: list[Identifier] = Field(min_length=1, max_length=50)
    instruction: str = Field(default="", max_length=4000)


class Claim(Input):
    claim_id: Identifier


class BridgeIssue(Input):
    issue: Literal["connection", "return_unknown"]


class IsolatedConsent(Input):
    target_id: Identifier
    runner: IsolatedRunner
    model: Label
    consent: Literal[True]


class Confirm(Input):
    isolated: IsolatedConsent | None = None
    replaces: Identifier | None = None


class ResultItem(Input):
    annotation_id: Identifier
    kind: Literal["suggestion", "question", "no_change"]
    text: str = Field(max_length=16384)


class Result(Input):
    doc_id: Identifier
    submission_id: Identifier
    items: list[ResultItem] = Field(min_length=1, max_length=50)
    model: Label | None = None


class Decision(Input):
    id: Identifier
    action: Literal["accept", "reject"]


class Decide(Input):
    items: list[Decision] = Field(min_length=1, max_length=50)


class Reply(Input):
    isolated: IsolatedConsent | None = None
    annotation_id: Identifier
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]

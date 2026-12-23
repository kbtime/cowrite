from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from app.docs.schemas import Input

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^[\w-]+$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class Target(Input):
    device: Label
    assistant: Label
    session: Identifier
    channel: Literal["manual"] = "manual"


class Preview(Input):
    target_id: Identifier
    annotation_ids: list[Identifier] = Field(min_length=1, max_length=50)
    instruction: str = Field(default="", max_length=4000)


class Claim(Input):
    claim_id: Identifier


class Confirm(Input):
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
    annotation_id: Identifier
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]

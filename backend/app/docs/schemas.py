from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_BYTES = 2 * 1024 * 1024
MAX_TAGS = 8
MAX_TAG_LEN = 30
MAX_FOLDER_NAME_LEN = 60
RESERVED_FOLDER_NAMES = frozenset({"全部文档", "未归档"})
Status = Literal["pending_review", "revising", "finalized"]


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def normalize_tags(raw: list[str]) -> list[str]:
    if len(raw) > 50:
        raise ValueError("单次传入标签数量过多")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("标签须为字符串")
        tag = item.strip()
        if not tag:
            raise ValueError("标签不能为空")
        if len(tag) > MAX_TAG_LEN:
            raise ValueError(f"单个标签不能超过 {MAX_TAG_LEN} 字符")
        if _has_control_chars(tag):
            raise ValueError("标签不能包含控制字符")
        key = tag.casefold()
        if key not in seen:
            seen.add(key)
            out.append(tag)
    if len(out) > MAX_TAGS:
        raise ValueError(f"每篇文档最多设置 {MAX_TAGS} 个标签")
    return out


def normalize_folder_name(raw: str) -> str:
    if not isinstance(raw, str):
        raise ValueError("文件夹名称须为字符串")
    name = raw.strip()
    if not name or len(name) > MAX_FOLDER_NAME_LEN:
        raise ValueError(f"文件夹名称须为 1~{MAX_FOLDER_NAME_LEN} 字符")
    if "/" in name or "\\" in name or _has_control_chars(name):
        raise ValueError("文件夹名称不能包含斜杠或控制字符")
    if name in RESERVED_FOLDER_NAMES:
        raise ValueError("不能使用保留文件夹名称（全部文档、未归档）")
    return name


def parse_folder_path(raw: str) -> list[str]:
    if not isinstance(raw, str):
        raise ValueError("文件夹路径须为字符串")
    if "\\" in raw or _has_control_chars(raw):
        raise ValueError("文件夹路径不能包含反斜杠或控制字符")
    trimmed = raw.strip().strip("/")
    if not trimmed:
        raise ValueError("文件夹路径不能为空")
    raw_parts = trimmed.split("/")
    if any(not part.strip() for part in raw_parts):
        raise ValueError("文件夹路径不能包含空层级")
    if len(raw_parts) > 2:
        raise ValueError("文件夹最多支持 2 级")
    return [normalize_folder_name(part) for part in raw_parts]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Create(Input):
    title: str = Field(default="", max_length=300)
    content_md: str = Field(default="", max_length=MAX_BYTES)
    source_meta: dict[str, str] = Field(default_factory=dict)
    folder_id: str | None = Field(default=None, max_length=100)
    folder_path: str | None = Field(default=None, max_length=200)
    tags: list[str] = Field(default_factory=list)

    @field_validator("content_md")
    @classmethod
    def bound_content(cls, value):
        if len(value.encode("utf-8")) > MAX_BYTES or "\x00" in value:
            raise ValueError("正文须为不超过 2 MiB 的 UTF-8 文本")
        return value

    @field_validator("tags")
    @classmethod
    def bound_tags(cls, value):
        return normalize_tags(value)


class Version(Input):
    revision: int = Field(ge=1)
    content_revision: int | None = Field(default=None, ge=1)


class Patch(Input):
    revision: int | None = Field(default=None, ge=1)
    content_revision: int | None = Field(default=None, ge=1)
    sync_version: int | None = Field(default=None, ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    content_md: str | None = Field(default=None, max_length=MAX_BYTES)
    canonical_base_md: str | None = Field(default=None, max_length=MAX_BYTES)
    doc_json: dict[str, Any] | None = None
    status: Status | None = None
    confirm_pending: bool = False
    commit_baseline: bool = False
    folder_id: str | None = Field(default=None, max_length=100)
    folder_path: str | None = Field(default=None, max_length=200)
    tags: list[str] | None = None

    @model_validator(mode="after")
    def require_version(self):
        if self.revision is None and self.content_revision is None:
            raise ValueError("须提供 content_revision 或 revision")
        return self

    @field_validator("tags")
    @classmethod
    def bound_tags(cls, value):
        return normalize_tags(value) if value is not None else None

    @field_validator("content_md", "canonical_base_md")
    @classmethod
    def bound_content(cls, value):
        return Create.bound_content(value) if value is not None else None

    @field_validator("doc_json")
    @classmethod
    def bound_json(cls, value):
        if value is None:
            return None
        import json

        if len(json.dumps(value, ensure_ascii=False).encode()) > MAX_BYTES * 6:
            raise ValueError("编辑器数据过大")
        nodes = [(value, 0)]
        count = 0
        while nodes:
            node, depth = nodes.pop()
            count += 1
            if depth > 64 or count > 100000 or not isinstance(node, dict):
                raise ValueError("编辑器结构超出限制")
            if not isinstance(node.get("type"), str) or ("text" in node and not isinstance(node["text"], str)):
                raise ValueError("无效编辑器节点")
            marks = node.get("marks", [])
            if not isinstance(marks, list) or any(
                not isinstance(mark, dict)
                or not isinstance(mark.get("type"), str)
                or ("attrs" in mark and not isinstance(mark["attrs"], dict))
                for mark in marks
            ):
                raise ValueError("无效编辑器标记")
            children = node.get("content", [])
            if not isinstance(children, list):
                raise ValueError("无效编辑器结构")
            nodes.extend((child, depth + 1) for child in children)
        if value.get("type") != "doc":
            raise ValueError("须为 ProseMirror 文档")
        return value


class Annotation(Version):
    kind: Literal["modify", "delete", "insert"] = "modify"
    anchor_id: str = Field(default="", max_length=100)
    quote_text: str = Field(default="", max_length=MAX_BYTES)
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    instruction: str = Field(default="", max_length=8000)


class AnnotationPatch(Version):
    action: Literal["accept", "reject"] | None = None
    instruction: str | None = Field(default=None, max_length=8000)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)
    quote_text: str | None = Field(default=None, max_length=MAX_BYTES)
    partial_text: str | None = Field(default=None, max_length=MAX_BYTES)
    remaining_proposal_text: str | None = Field(default=None, max_length=MAX_BYTES)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("partial_text", "remaining_proposal_text")
    @classmethod
    def bound_partial(cls, value):
        return Create.bound_content(value) if value is not None else None


class Proposal(Input):
    annotation_id: str | None = None
    mode: Literal["annotations", "full_doc"] = "annotations"
    mark_index: int | None = Field(default=None, ge=1)
    quote_text: str | None = Field(default=None, max_length=MAX_BYTES)
    context_before: str | None = Field(default=None, max_length=500)
    context_after: str | None = Field(default=None, max_length=500)
    text: str = Field(max_length=MAX_BYTES)
    note: str = Field(default="", max_length=2000)

    @field_validator("text", "quote_text")
    @classmethod
    def bound_text(cls, value):
        return Create.bound_content(value) if value is not None else None


class RestoreSnapshot(Version):
    reopen_annotation_ids: list[str] = Field(default_factory=list, max_length=100)


class Proposals(Version):
    model: str = Field(default="agent", max_length=120)
    proposals: list[Proposal] = Field(min_length=1, max_length=100)


class Revise(Version):
    mode: Literal["annotations", "full_doc"] = "annotations"
    annotation_ids: list[str] = Field(default_factory=list, max_length=100)
    global_instruction: str = Field(default="", max_length=8000)
    follow_up: str = Field(default="", max_length=8000)
    model: Literal["fast", "reasoning"] = "fast"
    model_id: str | None = Field(default=None, max_length=40)
    model_confirmation: str | None = Field(default=None, min_length=64, max_length=64)


class Draft(Input):
    title: str = Field(default="", max_length=300)
    instruction: str = Field(min_length=1, max_length=12000)
    model: Literal["fast", "reasoning"] = "fast"
    model_id: str | None = Field(default=None, max_length=40)
    model_confirmation: str | None = Field(default=None, min_length=64, max_length=64)
    suggest_organization: bool = False
    organize_confirmation: str | None = Field(default=None, min_length=64, max_length=64)
    reference_plan_id: str | None = Field(default=None, min_length=1, max_length=100)
    confirm_reference_conflicts: bool = False
    folder_id: str | None = Field(default=None, max_length=100)
    folder_path: str | None = Field(default=None, max_length=200)
    tags: list[str] = Field(default_factory=list)

    @field_validator("tags")
    @classmethod
    def bound_tags(cls, value):
        return normalize_tags(value)


class DocMetaPatch(Input):
    folder_id: str | None = Field(default=None, max_length=100)
    folder_path: str | None = Field(default=None, max_length=200)
    tags: list[str] | None = None

    @field_validator("tags")
    @classmethod
    def bound_tags(cls, value):
        return normalize_tags(value) if value is not None else None


class DocStatusPatch(Input):
    status: Status
    revision: int | None = Field(default=None, ge=1)
    content_revision: int | None = Field(default=None, ge=1)
    sync_version: int | None = Field(default=None, ge=1)
    confirm_pending: bool = False


class AutoTagRequest(Input):
    mode: Literal["merge", "replace"] = "merge"
    model_confirmation: str | None = Field(default=None, min_length=64, max_length=64)


class OrganizationDecision(Input):
    content_revision: int = Field(ge=1)
    sync_version: int = Field(ge=1)
    apply_tags: bool = False
    apply_folder: bool = False


class AutoTagOut(BaseModel):
    tags: list[str]
    added: list[str]
    sync_version: int
    content_revision: int
    updated_at: str


class FolderCreate(Input):
    name: str | None = Field(default=None, max_length=120)
    parent_id: str | None = Field(default=None, max_length=100)
    path: str | None = Field(default=None, max_length=200)


class FolderPatch(Input):
    name: str | None = Field(default=None, max_length=120)
    parent_id: str | None = Field(default=None, max_length=100)


class FolderOut(BaseModel):
    id: str
    name: str
    parent_id: str | None
    path: str
    doc_count: int
    created_at: str
    updated_at: str


class FoldersListing(BaseModel):
    items: list[FolderOut]
    unfiled_count: int
    total_count: int


class TagCount(BaseModel):
    name: str
    count: int


class Batch(Version):
    annotation_ids: list[str] = Field(min_length=1, max_length=100)
    action: Literal["accept", "reject"]
    expected_versions: dict[str, int] | None = None

    @field_validator("expected_versions")
    @classmethod
    def check_expected_versions(cls, value):
        if value is None:
            return None
        for key, ver in value.items():
            if not isinstance(key, str) or not key:
                raise ValueError("expected_versions 键须为有效批注 ID")
            if isinstance(ver, bool) or not isinstance(ver, int) or ver < 1:
                raise ValueError("expected_versions 值须为正整数")
        return value


class AnnotationOut(BaseModel):
    id: str
    doc_id: str
    kind: Literal["modify", "delete", "insert", "full_doc"]
    anchor_id: str
    quote_text: str
    context_before: str
    context_after: str
    start: int
    end: int
    anchor_valid: bool
    instruction: str
    status: Literal["open", "proposed", "accepted", "rejected"]
    proposal_text: str | None
    proposal_note: str | None
    proposal_model: str | None
    version: int
    created_at: str
    updated_at: str
    proposer_label: str | None = None
    proposer_kind: str | None = None
    proposed_at: str | None = None
    recorded_model: str | None = None
    recorded_model_source: str | None = None
    commenter_label: str | None = None
    has_revision_history: bool = False
    proposal_origin_verified: bool = True


class ManualDiff(BaseModel):
    id: str
    before: str
    after: str
    base_start: int
    base_end: int
    start: int
    end: int
    paragraph: int


class MarkSemanticBrief(BaseModel):
    label: str
    instruction: str


class SemanticMark(BaseModel):
    type: Literal["red", "yellow", "green", "bold", "italic", "underline", "wavyUnderline", "strike"]
    text: str
    paragraph: int
    start: int | None
    end: int | None
    context_before: str
    context_after: str
    label: str = ""
    instruction: str = ""


class DocSummary(BaseModel):
    id: str
    title: str
    status: Status
    source_type: Literal["manual", "upload", "ai_draft", "bot_push"]
    source_meta: dict[str, str]
    revision: int
    content_revision: int
    sync_version: int
    created_at: str
    updated_at: str
    review_url: str
    pending_count: int
    latest_final_version: int | None = None
    folder_id: str | None = None
    folder_path: str | None = None
    tags: list[str] = Field(default_factory=list)


class Doc(DocSummary):
    content_md: str
    base_content_md: str
    doc_json: dict[str, Any] | None
    annotations: list[AnnotationOut]
    manual_diffs: list[ManualDiff]
    semantic_marks: list[SemanticMark]
    mark_semantics: dict[str, MarkSemanticBrief] = Field(default_factory=dict)
    snapshot_count: int
    processed_count: int = 0
    organization_suggestion: dict[str, Any] | None = None
    organization_error: str | None = None
    reference_source_count: int = 0
    undo_snapshot_id: str | None = None


class DocSync(BaseModel):
    changed: bool
    content_changed: bool
    meta_changed: bool
    revision: int
    content_revision: int
    sync_version: int
    updated_at: str
    title: str | None = None
    status: Status | None = None
    folder_id: str | None = None
    folder_path: str | None = None
    tags: list[str] | None = None
    pending_count: int | None = None
    processed_count: int | None = None
    snapshot_count: int | None = None
    latest_final_version: int | None = None
    annotations: list[AnnotationOut] | None = None


class ListSync(BaseModel):
    doc_count: int
    max_updated_at: str | None
    max_sync_version: int
    sync_version_sum: int = 0
    folder_count: int
    folder_max_updated_at: str | None


class Listing(BaseModel):
    items: list[DocSummary]
    total: int
    page: int
    page_size: Literal[20, 50]
    status_counts: dict[str, int] = Field(default_factory=dict)
    tags: list[TagCount] = Field(default_factory=list)
    folders: list[FolderOut] = Field(default_factory=list)
    unfiled_count: int = 0
    total_count: int = 0
    sync: ListSync | None = None


class Snapshot(BaseModel):
    id: str
    doc_id: str
    version_no: int
    trigger: str
    title: str
    content_md: str
    doc_json: dict[str, Any] | None
    created_at: str
    summary: str = ""


class Snapshots(BaseModel):
    items: list[Snapshot]

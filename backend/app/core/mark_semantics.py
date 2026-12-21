"""Custom semantics and AI revision instructions for the 8 review marks."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from dataclasses import dataclass

from app.clock import Clock

MARK_SEMANTICS_SETTING_KEY = "review_mark_semantics_json"
MARK_KEYS: tuple[str, ...] = (
    "red",
    "yellow",
    "green",
    "bold",
    "italic",
    "underline",
    "wavyUnderline",
    "strike",
)
MARK_KEY_SET: frozenset[str] = frozenset(MARK_KEYS)
MAX_MARK_LABEL_LEN = 20
MAX_MARK_INSTRUCTION_LEN = 160
EMPTY_INSTRUCTION_PROMPT_FALLBACK = "仅视觉强调，除非另有批注无需改写"


@dataclass(frozen=True)
class MarkSemanticSpec:
    key: str
    label: str
    instruction: str


DEFAULT_MARK_SEMANTICS: tuple[MarkSemanticSpec, ...] = (
    MarkSemanticSpec(key="red", label="标红", instruction="重点修改或重写，修正事实、逻辑或表达问题"),
    MarkSemanticSpec(key="yellow", label="标黄", instruction="存疑或待优化，补充细节、论据或进一步细化"),
    MarkSemanticSpec(key="green", label="标绿", instruction="重点保留，维持此处原意与表达风格"),
    MarkSemanticSpec(key="bold", label="加粗", instruction=""),
    MarkSemanticSpec(key="italic", label="斜体", instruction=""),
    MarkSemanticSpec(key="underline", label="下划线", instruction="重点关注，核对措辞并保持清晰准确"),
    MarkSemanticSpec(key="wavyUnderline", label="波浪线", instruction="措辞存疑或不够通顺，请润色优化表达"),
    MarkSemanticSpec(key="strike", label="删除线", instruction="建议删除或大幅精简此处内容"),
)
DEFAULT_MARK_BY_KEY: dict[str, MarkSemanticSpec] = {spec.key: spec for spec in DEFAULT_MARK_SEMANTICS}


def _strip_control_chars(raw: str, *, collapse_spaces: bool = False) -> str:
    cleaned = re.sub(r"[\r\n\t\x85]+", " ", raw)
    cleaned = "".join(ch for ch in cleaned if unicodedata.category(ch) != "Cc")
    if collapse_spaces:
        cleaned = re.sub(r" {2,}", " ", cleaned)
    return cleaned.strip()


def validate_mark_label(raw: str) -> str:
    if not isinstance(raw, str):
        raise ValueError("标记短标签须为字符串")
    cleaned = _strip_control_chars(raw, collapse_spaces=True)
    if not cleaned:
        raise ValueError("标记短标签不能为空")
    if len(cleaned) > MAX_MARK_LABEL_LEN:
        raise ValueError(f"标记短标签不能超过 {MAX_MARK_LABEL_LEN} 字符")
    return cleaned


def validate_mark_instruction(raw: str) -> str:
    if not isinstance(raw, str):
        raise ValueError("审阅指令须为字符串")
    cleaned = _strip_control_chars(raw, collapse_spaces=False)
    if len(cleaned) > MAX_MARK_INSTRUCTION_LEN:
        raise ValueError(f"审阅指令不能超过 {MAX_MARK_INSTRUCTION_LEN} 字符")
    return cleaned


def _load_stored_map(db: sqlite3.Connection) -> dict[str, dict[str, str]] | None:
    row = db.execute("SELECT value_json FROM app_settings WHERE key=?", (MARK_SEMANTICS_SETTING_KEY,)).fetchone()
    if not row:
        return None
    try:
        parsed = json.loads(row["value_json"])
    except (ValueError, TypeError):
        return None
    raw_items = parsed.get("items") if isinstance(parsed, dict) else None
    if not isinstance(raw_items, dict):
        return None
    sanitized: dict[str, dict[str, str]] = {}
    for key, val in raw_items.items():
        if key not in MARK_KEY_SET or not isinstance(val, dict):
            continue
        default_spec = DEFAULT_MARK_BY_KEY[key]
        raw_label = val.get("label")
        label = (
            _strip_control_chars(raw_label, collapse_spaces=True)[:MAX_MARK_LABEL_LEN].strip()
            if isinstance(raw_label, str)
            else ""
        )
        if not label:
            label = default_spec.label
        raw_inst = val.get("instruction")
        instruction = (
            _strip_control_chars(raw_inst, collapse_spaces=False)[:MAX_MARK_INSTRUCTION_LEN].strip()
            if isinstance(raw_inst, str)
            else default_spec.instruction
        )
        sanitized[key] = {"label": label, "instruction": instruction}
    return sanitized


def default_mark_semantics_map() -> dict[str, dict[str, str]]:
    return {spec.key: {"label": spec.label, "instruction": spec.instruction} for spec in DEFAULT_MARK_SEMANTICS}


def resolve_mark_semantics(db: sqlite3.Connection) -> dict:
    stored = _load_stored_map(db) or {}
    items: list[dict[str, str]] = []
    for spec in DEFAULT_MARK_SEMANTICS:
        override = stored.get(spec.key)
        label = override["label"] if override is not None else spec.label
        instruction = override["instruction"] if override is not None else spec.instruction
        items.append(
            {
                "key": spec.key,
                "label": label,
                "instruction": instruction,
                "default_label": spec.label,
                "default_instruction": spec.instruction,
            }
        )
    is_default = all(
        item["label"] == item["default_label"] and item["instruction"] == item["default_instruction"] for item in items
    )
    return {"items": items, "is_default": is_default}


def resolve_mark_semantics_map(db: sqlite3.Connection) -> dict[str, dict[str, str]]:
    return {
        item["key"]: {"label": item["label"], "instruction": item["instruction"]}
        for item in resolve_mark_semantics(db)["items"]
    }


def save_mark_semantics(db: sqlite3.Connection, clock: Clock, items: list[dict[str, str]]) -> dict:
    mapping = default_mark_semantics_map()
    seen: set[str] = set()
    for entry in items:
        key = entry.get("key")
        if not isinstance(key, str) or key not in MARK_KEY_SET:
            raise ValueError(f"不支持的审阅标记类型: {key}")
        if key in seen:
            raise ValueError(f"重复的审阅标记类型: {key}")
        seen.add(key)
        mapping[key] = {
            "label": validate_mark_label(entry.get("label", "")),
            "instruction": validate_mark_instruction(entry.get("instruction", "")),
        }

    is_all_default = all(
        mapping[spec.key]["label"] == spec.label and mapping[spec.key]["instruction"] == spec.instruction
        for spec in DEFAULT_MARK_SEMANTICS
    )
    if is_all_default:
        db.execute("DELETE FROM app_settings WHERE key=?", (MARK_SEMANTICS_SETTING_KEY,))
    else:
        now = clock.now_iso()
        db.execute(
            "INSERT INTO app_settings(key, value_json, updated_at) VALUES(?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
            (MARK_SEMANTICS_SETTING_KEY, json.dumps({"items": mapping}, ensure_ascii=False), now),
        )
    db.commit()
    return resolve_mark_semantics(db)


def reset_mark_semantics(db: sqlite3.Connection) -> dict:
    db.execute("DELETE FROM app_settings WHERE key=?", (MARK_SEMANTICS_SETTING_KEY,))
    db.commit()
    return resolve_mark_semantics(db)


def format_mark_semantics_prompt(semantics_map: dict[str, dict[str, str]]) -> str:
    lines = ["用户约定的 8 类审阅标记（semantic_marks.type）修订语义如下，请严格遵循："]
    for key in MARK_KEYS:
        spec = semantics_map.get(key)
        default_spec = DEFAULT_MARK_BY_KEY[key]
        label = (spec.get("label") if isinstance(spec, dict) else None) or default_spec.label
        raw_inst = spec.get("instruction") if isinstance(spec, dict) else default_spec.instruction
        inst = (raw_inst or "").strip() or EMPTY_INSTRUCTION_PROMPT_FALLBACK
        lines.append(f"- {key}（{label}）：{inst}")
    lines.append("若同一文本同时存在批注与标记，请结合两者要求；标注为「仅视觉强调」的标记不可擅自改写。")
    return "\n".join(lines)

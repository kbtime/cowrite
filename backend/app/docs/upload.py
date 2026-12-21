"""Authenticated, incremental multipart upload with a hard wire/file byte budget."""

import json
import tempfile
from pathlib import Path

from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header

from app.docs.schemas import MAX_BYTES, Create
from app.errors import ApiError

_FIELD_LIMITS = {"folder_id": 200, "folder_path": 400, "tags": 2048}


def _parse_tags_field(values: list[str]) -> list[str]:
    tags: list[str] = []
    for raw in values:
        text = raw.strip()
        if not text:
            continue
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except ValueError as exc:
                raise ApiError(422, "invalid_tags", "标签字段格式无效") from exc
            if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
                raise ApiError(422, "invalid_tags", "标签须为字符串数组")
            tags.extend(parsed)
        else:
            tags.extend(part for part in text.replace("，", ",").split(",") if part.strip())
    return tags


async def read_markdown(request):
    media, options = parse_options_header(request.headers.get("content-type", ""))
    boundary = options.get(b"boundary", b"")
    if media != b"multipart/form-data" or not boundary or len(boundary) > 200:
        raise ApiError(422, "invalid_upload", "请选择一份 Markdown 文件")
    wire_limit = MAX_BYTES + 64 * 1024
    try:
        length = int(request.headers.get("content-length", "0"))
    except ValueError as exc:
        raise ApiError(422, "invalid_upload", "上传长度无效") from exc
    if length > wire_limit:
        raise ApiError(413, "too_large", "文档不能超过 2 MiB")
    headers, key, value = {}, bytearray(), bytearray()
    file_count, size, wire_size = 0, 0, 0
    name, complete, part_ready = "", False, False
    current_field = ""
    field_buf = bytearray()
    field_values: dict[str, list[str]] = {"folder_id": [], "folder_path": [], "tags": []}
    with tempfile.SpooledTemporaryFile(max_size=256 * 1024) as spool:

        def part_begin():
            nonlocal part_ready, current_field
            headers.clear()
            field_buf.clear()
            part_ready = False
            current_field = ""

        def header_field(data, start, end):
            key.extend(data[start:end])
            if len(key) > 128:
                raise ApiError(422, "invalid_upload", "上传头字段过长")

        def header_value(data, start, end):
            value.extend(data[start:end])
            if len(value) > 4096:
                raise ApiError(422, "invalid_upload", "上传头字段过长")

        def header_end():
            headers[bytes(key).lower()] = bytes(value)
            key.clear()
            value.clear()

        def headers_finished():
            nonlocal file_count, name, part_ready, current_field
            disposition, params = parse_options_header(headers.get(b"content-disposition", b""))
            if disposition != b"form-data":
                raise ApiError(422, "invalid_upload", "上传格式无效")
            field_name_raw = params.get(b"name", b"")
            if field_name_raw == b"file":
                if b"filename" not in params or file_count:
                    raise ApiError(422, "invalid_upload", "一次只能上传一份文件")
                try:
                    name = params[b"filename"].decode("utf-8").replace("\\", "/").split("/")[-1]
                except UnicodeDecodeError as exc:
                    raise ApiError(422, "invalid_text", "文件名须使用 UTF-8") from exc
                if Path(name).suffix.lower() not in {".md", ".markdown", ".txt"}:
                    raise ApiError(415, "unsupported_type", "仅支持 .md、.markdown 或 .txt 纯文本")
                file_count += 1
                current_field = "file"
                part_ready = True
                return
            try:
                field_name = field_name_raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ApiError(422, "invalid_upload", "上传字段名无效") from exc
            if field_name not in _FIELD_LIMITS or b"filename" in params:
                raise ApiError(422, "invalid_upload", "包含不支持的上传字段")
            if field_name in {"folder_id", "folder_path"} and field_values[field_name]:
                raise ApiError(422, "invalid_upload", "重复的上传元信息字段")
            current_field = field_name
            part_ready = True

        def part_data(data, start, end):
            nonlocal size
            if not part_ready:
                raise ApiError(422, "invalid_upload", "上传格式无效")
            if current_field == "file":
                size += end - start
                if size > MAX_BYTES:
                    raise ApiError(413, "too_large", "文档不能超过 2 MiB")
                spool.write(data[start:end])
                return
            limit = _FIELD_LIMITS[current_field]
            field_buf.extend(data[start:end])
            if len(field_buf) > limit:
                raise ApiError(422, "invalid_upload", "上传元信息字段过长")

        def part_end():
            if part_ready and current_field in _FIELD_LIMITS:
                try:
                    text = field_buf.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise ApiError(422, "invalid_text", "上传元信息须使用 UTF-8") from exc
                field_values[current_field].append(text)
                if sum(len(v.encode("utf-8")) for v in field_values[current_field]) > _FIELD_LIMITS[current_field]:
                    raise ApiError(422, "invalid_upload", "上传元信息字段过长")

        def done():
            nonlocal complete
            complete = True

        parser = MultipartParser(
            boundary,
            {
                "on_part_begin": part_begin,
                "on_header_field": header_field,
                "on_header_value": header_value,
                "on_header_end": header_end,
                "on_headers_finished": headers_finished,
                "on_part_data": part_data,
                "on_part_end": part_end,
                "on_end": done,
            },
        )
        try:
            async for chunk in request.stream():
                wire_size += len(chunk)
                if wire_size > wire_limit:
                    raise ApiError(413, "too_large", "文档不能超过 2 MiB")
                parser.write(chunk)
            parser.finalize()
        except MultipartParseError as exc:
            raise ApiError(422, "invalid_upload", "上传格式无效") from exc
        if file_count != 1 or not complete:
            raise ApiError(422, "invalid_upload", "上传不完整，请重新选择文件")
        spool.seek(0)
        try:
            content = spool.read().decode("utf-8-sig")
            Create.bound_content(content)
        except (UnicodeDecodeError, ValueError) as exc:
            raise ApiError(422, "invalid_text", "请上传 UTF-8 纯文本文件") from exc
        folder_id = field_values["folder_id"][0].strip() if field_values["folder_id"] else None
        folder_path = field_values["folder_path"][0].strip() if field_values["folder_path"] else None
        tags = _parse_tags_field(field_values["tags"])
        return name, content, {"folder_id": folder_id or None, "folder_path": folder_path or None, "tags": tags}

import json

from .faults import Rejected
from .limits import MAX_REQUEST


def invalid_constant(_):
    raise ValueError("Non-finite JSON number")


def body(handler):
    if handler.headers.get_content_type() != "application/json":
        raise Rejected("media_type", "提交格式应为 JSON", status=415)
    lengths = handler.headers.get_all("Content-Length", [])
    if handler.headers.get("Transfer-Encoding") is not None or len(lengths) != 1:
        raise Rejected("length_required", "需要一个明确的提交字节数", status=411)
    value = lengths[0]
    if not value.isascii() or not value.isdecimal() or len(value) > 9:
        raise Rejected("request_length", "提交字节数无效")
    length = int(value)
    if length > MAX_REQUEST:
        raise Rejected("request_limit", "提交内容超过字节预算", status=413)
    raw = handler.rfile.read(length)
    if len(raw) != length:
        raise Rejected("short_request", "提交字节未收完整")
    try:
        document = json.loads(raw, parse_constant=invalid_constant)
    except (ValueError, RecursionError) as exc:
        raise Rejected("bad_json", "提交的 JSON 无法读取") from exc
    if not isinstance(document, dict):
        raise Rejected("object_required", "提交内容须为 JSON 对象")
    return document


def send(handler, result, status=200):
    name = None
    if isinstance(result, tuple):
        content, kind, name = result
    else:
        content = json.dumps(result, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        kind = "application/json; charset=utf-8"
    handler.send_response(status)
    handler.send_header("Content-Type", kind)
    handler.send_header("Content-Length", str(len(content)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Cache-Control", "no-store")
    if name:
        handler.send_header("Content-Disposition", f'attachment; filename="{name}"')
    handler.end_headers()
    handler.wfile.write(content)

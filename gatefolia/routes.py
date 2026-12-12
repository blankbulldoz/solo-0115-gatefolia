from urllib.parse import parse_qs, urlsplit

from . import archive, contracts, page_demos, paging, register, samples
from .faults import Rejected
from .workbench import ACTIONS

PREFIX = "/gatefolia/v1/"
PAGE_SAMPLES = {"long-open": page_demos.long_open, "dense-flip": page_demos.dense_flip}


def get(path, vault):
    url = urlsplit(path)
    if not url.path.startswith(PREFIX):
        raise Rejected("not_found", "没有此入口", status=404)
    route = url.path[len(PREFIX):].split("/")
    try:
        options = parse_qs(url.query, max_num_fields=8)
    except ValueError as exc:
        raise Rejected("query_limit", "查询参数超限") from exc
    match route:
        case ["sample", name]:
            version = options.get("version", ["1"])[0]
            if version not in ("1", "2"):
                raise Rejected("version", "样件仅有第一代和第二代格式")
            raw = samples.issue(name, int(version), options.get("fault", ["none"])[0])
            return raw, "application/octet-stream", f"gatefolia-{name}-{version}.gfs"
        case ["pages", name]:
            builder = PAGE_SAMPLES.get(name)
            if builder is None:
                raise Rejected("sample_missing", "没有此分页样件", status=404)
            program = builder()
            frames = paging.paginate(program)
            document = {
                "group_id": paging.group_identity(program).hex(),
                "page_count": len(frames),
                "page_bytes": paging.PAGE_BYTES,
                "pages": [contracts.binary(frame) for frame in frames],
            }
            return document
        case ["original", key]:
            raw = archive.original(vault, contracts.digest(key))
            return raw, "application/octet-stream", f"gatefolia-{key[:12]}.gfs"
        case ["receipt", key]:
            return register.receipt(vault, contracts.digest(key))
        case ["register"]:
            wave_id = options.get("wave_id", [None])[0]
            return register.recent(vault, contracts.digest(wave_id) if wave_id is not None else None)
        case ["ready"]:
            return {"ready": True}
        case _:
            raise Rejected("not_found", "没有此入口", status=404)


def post(path, vault, body):
    action = ACTIONS.get(path[len(PREFIX):]) if path.startswith(PREFIX) else None
    if action is None:
        raise Rejected("not_found", "没有此入口", status=404)
    return action(vault, body)

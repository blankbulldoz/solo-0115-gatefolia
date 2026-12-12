from urllib.parse import parse_qs, urlsplit

from . import archive, contracts, readbacks, register, samples
from .faults import Rejected
from .workbench import ACTIONS

PREFIX = "/gatefolia/v1/"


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
        case ["readback-sample", name]:
            return samples.readback_sheet(name)
        case ["original", key]:
            raw = archive.original(vault, contracts.digest(key))
            return raw, "application/octet-stream", f"gatefolia-{key[:12]}.gfs"
        case ["readback", key]:
            revision = options.get("revision", [None])[0]
            if revision is not None:
                if not revision.isascii() or not revision.isdecimal():
                    raise Rejected("revision", "结论版本须为正整数")
                revision = int(revision)
            return readbacks.load(vault, contracts.readback_key(key), revision)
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

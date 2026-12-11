from pathlib import Path

WEB_ROOT = Path(__file__).with_name("web")
ENTRY = {"/": ("index.html", "text/html; charset=utf-8")}
ALLOWED = {
    **ENTRY,
    **{f"/desk/{name}": (name, "text/javascript; charset=utf-8")
       for name in ("desk.js", "client.js", "plot.js", "register.js", "display.js", "handover.js")},
    "/desk/workbench.css": ("workbench.css", "text/css; charset=utf-8"),
    "/desk/scope.css": ("scope.css", "text/css; charset=utf-8"),
}


def load(path):
    mapping = ALLOWED.get(path)
    if mapping:
        name, kind = mapping
        return (WEB_ROOT / name).read_bytes(), kind, None
    return None

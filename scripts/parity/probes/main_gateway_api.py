"""Run with `main`'s Python (cwd = main's checkout): print the HTTP routes of `main`'s gateway API server as JSON rows.

The table is `main`'s own: `APIServerAdapter._http_route_table`, the rows `connect()` registers (each also mirrored
under `/p/{profile}`), read on a stand-in `self` whose attributes are the class's handlers. `where` is the
handler's definition.
"""

import inspect
import json
import re
import sys
from pathlib import Path

_PARAM = re.compile(r"\{[^}]*\}")


class _Self:
    """Enough of an adapter for the route table: every attribute is the class's own (an unbound handler)."""

    def __init__(self, cls: type) -> None:
        self._cls = cls

    def __getattr__(self, name: str) -> object:
        return getattr(self._cls, name)


def _where(handler: object, root: Path) -> str:
    code = getattr(inspect.unwrap(handler), "__code__", None)  # type: ignore[arg-type]
    if code is None:
        return ""
    return f"{Path(code.co_filename).resolve().relative_to(root).as_posix()}:{code.co_firstlineno}"


def _label(handler: object) -> str:
    doc = inspect.getdoc(handler) or ""
    return doc.splitlines()[0] if doc else ""


def _target(handler: object) -> object:
    """The function a `_room_grant_delegate`/`_run_route_delegate` wrapper forwards to, else the handler."""
    if "_delegate.<locals>" not in getattr(handler, "__qualname__", ""):
        return handler
    import gateway.platforms.api_server_room_grants as grants
    import gateway.platforms.api_server_runs as runs

    name = getattr(handler, "__name__", "")
    return getattr(grants, name, None) or getattr(runs, name, None) or handler


def main() -> None:
    root = Path.cwd().resolve()
    from gateway.platforms.api_server import APIServerAdapter

    out = []
    for method, path, handler in APIServerAdapter._http_route_table(_Self(APIServerAdapter)):  # type: ignore[arg-type]
        handler = _target(handler)
        doc = _label(handler)
        label = doc if path in doc else f"{method} {path} {doc}".strip()
        out.append({"id": f"{method} {_PARAM.sub('{}', path)}", "label": label, "where": _where(handler, root)})
    ingress = APIServerAdapter._handle_profile_ingress
    out.append({"id": "ANY /p/{}/", "label": "/p/{profile}/... mirrors every route for a served profile and its "
                "platforms' ingress", "where": _where(ingress, root)})
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()

"""Restore verified line counts, or derive them from an old edit preview."""

import json
from collections.abc import Mapping

from hermes.core.edits import FileEdit
from hermes.core.text import strip_ansi


def restore(raw: object) -> tuple[FileEdit, ...]:
    if not isinstance(raw, list):
        return ()
    changes = []
    for record in raw:
        match record:
            case {"path": str(path), "host_path": bool(host), "added": int(added), "removed": int(removed)}:
                if (not path or not path.isprintable() or isinstance(added, bool) or isinstance(removed, bool)
                        or not (0 <= added <= 2**31 and 0 <= removed <= 2**31)):
                    return ()
                changes.append(FileEdit(path, added, removed, host))
            case _:
                return ()
    return tuple(changes)


def historical(name: str, content: str, metadata: Mapping[str, object] | None) -> tuple[FileEdit, ...]:
    """Main stored rendered diffs next to the tool result. Patch carries the raw diff itself."""
    if name not in {"write_file", "patch", "edit_file"}:
        return ()
    try:
        result = json.loads(content)
    except (ValueError, RecursionError):
        return ()
    if not isinstance(result, dict) or result.get("error") or result.get("success") is False:
        return ()
    sidecar = (metadata or {}).get("tool_result_metadata")
    inline = sidecar.get("inline_diff") if isinstance(sidecar, dict) else None
    diff = result.get("diff") or result.get("inline_diff") or inline
    if not isinstance(diff, str) or not diff:
        return ()
    paths = result.get("files_modified")
    path = next((p for key in ("resolved_path", "path", "file", "filepath")
                 if isinstance(p := result.get(key), str) and p), None)
    if not path and isinstance(paths, list) and len(paths) == 1 and isinstance(paths[0], str):
        path = paths[0]
    if not path:
        return ()
    lines = strip_ansi(diff).splitlines()
    added = sum(line.startswith("+") and not line.startswith("+++ ") for line in lines)
    removed = sum(line.startswith("-") and not line.startswith("--- ") for line in lines)
    # Main captured write_file previews from local snapshots only. A patch
    # supplied its own diff even on a guest with the same absolute paths.
    host = name == "write_file" and inline == diff
    return (FileEdit(path, added, removed, host),) if added or removed else ()

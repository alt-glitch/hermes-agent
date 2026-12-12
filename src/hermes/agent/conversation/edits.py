"""Read old edit previews without exposing the patch or its ANSI markup to a client."""

import json
import re
from collections.abc import Mapping

from hermes.core.edits import FileEdit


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
    lines = re.sub(r"\x1b\[[0-9;]*m", "", diff).splitlines()
    added = sum(line.startswith("+") and not line.startswith("+++ ") for line in lines)
    removed = sum(line.startswith("-") and not line.startswith("--- ") for line in lines)
    return (FileEdit(path, added, removed, True),) if added or removed else ()

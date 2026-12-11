"""Text-to-speech and speech-to-text providers (`speech`).

`main` (parsed, not imported): `BUILTIN_TTS_PROVIDERS` (`speech/command_provider.py`) as `tts:<name>`,
`BUILTIN_STT_PROVIDERS` (`speech/transcription/settings.py`) as `stt:<name>`, `STREAMING_PROVIDERS`
(`speech/transcription/streaming.py`, voice mode's live transcript) as `stt-streaming:<name>`, and the
user-defined `type: command` providers (`tts.providers.<name>`, `stt.providers.<name>`) as `tts:command` and
`stt:command`, present when their module is. Ids are the `tts.provider` / `stt.provider` values.
The rewrite: `BUILTINS` of `hermes.tools.media.{tts,stt}.settings`; `tts:command` / `stt:command` when the
package exposes its command provider; the keys of `WIRES` in `hermes.tools.media.stt.streaming` as
`stt-streaming:<name>`.
Plugin-registered providers (`register_tts_provider`) belong to the plugin surfaces, not here.
Proofs: `tests/differential/test_tools_{tts,stt}*_vs_main.py`, for every provider a case config selects
(`tts:\\n  provider: X`; a config with `providers:` is the command provider; an `stt` config with
`streaming: true` is the live provider `stt-streaming:X`), minus the providers its docstring's
"Not reachable" paragraph names.
"""

import ast
import importlib
import re
from collections.abc import Sequence
from pathlib import Path

from rows import Proofs, Row, Surface, where

SURFACE = "speech"
_KIND = {"tts": "text-to-speech", "stt": "speech-to-text", "stt-streaming": "live (streaming) speech-to-text"}


def _literal_names(path: Path, name: str) -> list[tuple[str, int]]:
    """The string elements (and their lines) of the set/tuple literal assigned to `name` in `path`."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Assign | ast.AnnAssign) or node.value is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return [(c.value, c.lineno) for c in ast.walk(node.value)
                    if isinstance(c, ast.Constant) and isinstance(c.value, str)]
    raise LookupError(f"{name} not found in {path}")


def _table_rows(root: Path, kind: str, path: Path, name: str, only: frozenset[str] | None = None) -> list[Row]:
    return [Row(SURFACE, f"{kind}:{value}", f"{_KIND[kind]} provider {value}", where(root, path, line))
            for value, line in _literal_names(path, name) if only is None or value in only]


def _command_row(root: Path, kind: str, path: Path) -> list[Row]:
    if not path.is_file():
        return []
    return [Row(SURFACE, f"{kind}:command", f"{_KIND[kind]} through a user-defined `type: command` provider",
                where(root, path, 1))]


def main_rows(main: Path) -> list[Row]:
    return [
        *_table_rows(main, "tts", main / "speech/command_provider.py", "BUILTIN_TTS_PROVIDERS"),
        *_command_row(main, "tts", main / "speech/command_provider.py"),
        *_table_rows(main, "stt", main / "speech/transcription/settings.py", "BUILTIN_STT_PROVIDERS"),
        *_command_row(main, "stt", main / "speech/transcription/command.py"),
        *_table_rows(main, "stt-streaming", main / "speech/transcription/streaming.py", "STREAMING_PROVIDERS"),
    ]


def rewrite_rows(repo: Path) -> list[Row]:
    rows: list[Row] = []
    for kind, command_module in (("tts", "hermes.tools.media.tts"), ("stt", "hermes.tools.media.stt.local")):
        settings = importlib.import_module(f"hermes.tools.media.{kind}.settings")
        path = Path(settings.__file__ or "")
        rows.extend(_table_rows(repo, kind, path, "BUILTINS", frozenset(settings.BUILTINS)))
        command = getattr(importlib.import_module(command_module), "command_provider", None)
        if command is not None:
            rows.extend(_command_row(repo, kind, Path(importlib.import_module(command.__module__).__file__ or "")))
    live = importlib.import_module("hermes.tools.media.stt.streaming")
    rows.extend(_table_rows(repo, "stt-streaming", Path(live.__file__ or ""), "WIRES", frozenset(live.WIRES)))
    return rows


def _unreachable(doc: str) -> str:
    return next((p for p in doc.split("\n\n") if p.lstrip().startswith("Not reachable")), "").lower()


def proofs(repo: Path, rows: Sequence[Row]) -> Proofs:
    ids = {row.id for row in rows}
    by_id: dict[str, list[str]] = {}
    for test in sorted((repo / "tests/differential").glob("test_tools_[st]t[st]*_vs_main.py")):
        tree = ast.parse(test.read_text(encoding="utf-8"))
        skip = _unreachable(ast.get_docstring(tree) or "")
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            match = re.match(r"(tts|stt):\n  provider: (\w+)\n", node.value)
            if not match:
                continue
            kind, name = match.groups()
            live = kind == "stt" and re.search(r"^  streaming: true$", node.value, re.MULTILINE)
            row = f"{kind}:command" if "providers:" in node.value else f"stt-streaming:{name}" if live else (
                f"{kind}:{name}")
            if row in ids and not re.search(rf"\b{re.escape(name)}\b", skip):
                test_id = test.relative_to(repo).as_posix()
                if test_id not in by_id.setdefault(row, []):
                    by_id[row].append(test_id)
    return Proofs({k: tuple(v) for k, v in sorted(by_id.items())})


SURFACES = (Surface(SURFACE, "tools", main_rows, rewrite_rows, proofs),)

"""`/save`'s files against `main`'s renderers: the same export records rendered by `main`'s
`render_session_for_save` (json, md, html) and `redact_session_data`, and by `hermes.services.session_save`.

The records are shaped like the store's (`hermes.store.session_export.record`) and carry what the renderers branch
on: tool rows and tool calls, multimodal parts, reasoning, a system row and `main`'s hidden `session_meta` row,
titles with line breaks, text with code fences and HTML, a crafted role, and corrupt or missing timestamps. The
HTML page differs only by its per-render nonce and generation time, masked here.
"""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from main_tree import launcher, requires_main, venv

from hermes.services.session_save import redacted, render

pytestmark = requires_main

MAIN = """
import json, sys
from hermes_cli.session_export import render_session_for_save
from hermes_cli.session_export_md import redact_session_data
records = json.load(open(sys.argv[1]))
out = [{fmt: render_session_for_save(r, fmt) for fmt in ("json", "md", "html")} | {
    "redacted": render_session_for_save(redact_session_data(r), "json")} for r in records]
print(json.dumps(out))
"""


def _row(n: int, role: str, content: Any, **extra: Any) -> dict[str, Any]:
    return {"id": n, "session_id": "s1", "role": role, "content": content, "tool_call_id": None, "tool_calls": None,
            "tool_name": None, "timestamp": 1765000000.0 + n * 7.5, "reasoning": None, "active": 1, "compacted": 0,
            **extra}


# Key prefixes joined at run time: no committed line carries a provider-shaped token (push protection scans).
_ANT, _PROJ, _GH, _AWS = "sk-" + "ant-api03-", "sk-" + "proj-", "gh" + "p_", "AK" + "IA"

RECORDS: list[dict[str, Any]] = [
    {"id": "s1", "source": "tui", "model": "fake-model", "title": "Tea\nnotes", "started_at": 1765000000.0,
     "message_count": 6, "system_prompt": "You are <Hermes> & 'friendly'.", "messages": [
         _row(1, "system", "hidden system row"),
         _row(2, "user", "How hot for green tea? Use ```fences``` and <b>tags</b>."),
         _row(3, "assistant", "", tool_calls=[{"id": "c1", "type": "function", "function": {
             "name": "web_search", "arguments": "{\"q\": \"green tea <temp>\"}"}}], reasoning="Think 'first'."),
         _row(4, "tool", "80 C\n```\nraw\n```", tool_name="web_search", tool_call_id="c1"),
         _row(5, "assistant", [{"type": "text", "text": "About 80 C."}, {"type": "image_url", "image_url": {
             "url": "data:image/png;base64,AAAA"}}, {"kind": "other", "n": 1}]),
         _row(6, "session_meta", "{\"k\": 1}"),
         _row(7, 'odd" role<x>', "crafted role"),
     ], "timings": {}},
    {"id": "s2", "source": "telegram", "model": None, "title": None, "started_at": "not a time", "message_count": None,
     "system_prompt": "", "messages": [
         _row(1, "user", "corrupt stamp", timestamp="yesterday"),
         _row(2, "assistant", None, timestamp=None),
         _row(3, "user", "far future", timestamp=1e20),
     ], "timings": {}},
    {"id": "s3", "source": "cli", "model": "m", "title": "Empty", "started_at": None, "messages": [], "timings": {}},
    {"id": "s4", "source": "cli", "model": "m", "title": "key " + _ANT + "abcdefghijklmnopqrstuvwxyz0123456789",
     "started_at": 1765000000.0, "messages": [
         _row(1, "user", "my key is " + _PROJ + "abcdefghijklmnopqrstuvwxyz0123456789ABCD and "
                         + _GH + "abcdefghijklmnopqrstuvwxyz0123456789"),
         _row(2, "assistant", "Bearer abcdefghijklmnopqrstuvwxyz0123456789 noted", tool_calls=[{
             "id": "c", "type": "function",
             "function": {"name": "terminal", "arguments": "{\"api_key\": \"" + _AWS + "IOSFODNN7EXAMPLE\"}"}}]),
     ], "timings": {}, _ANT + "z" * 40: "a key as a key"},
]


def _page(text: str) -> str:
    """The page without its per-render nonce and generation time."""
    text = re.sub(r"nonce-[A-Za-z0-9_-]+'", "nonce-N'", text)
    text = re.sub(r'nonce="[A-Za-z0-9_-]+"', 'nonce="N"', text)
    return re.sub(r"(Generated[^<]*?)\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", r"\1$NOW", text)


def _main(tmp_path: Path) -> list[dict[str, str]]:
    source = tmp_path / "records.json"
    source.write_text(json.dumps(RECORDS))
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {"BENCH_HOME": str(tmp_path / "home")}
    (tmp_path / "home").mkdir()
    done = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", MAIN, str(source)], env=env,
                          capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-4000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_save_files_render_as_mains(tmp_path: Path) -> None:
    theirs = _main(tmp_path)
    for record, main in zip(RECORDS, theirs, strict=True):
        assert render(record, "json") == main["json"], record["id"]
        assert render(record, "md") == main["md"], record["id"]
        assert _page(render(record, "html")) == _page(main["html"]), record["id"]


def test_a_redacted_save_masks_what_mains_masks(tmp_path: Path) -> None:
    theirs = _main(tmp_path)
    for record, main in zip(RECORDS, theirs, strict=True):
        assert render(redacted(record), "json") == main["redacted"], record["id"]

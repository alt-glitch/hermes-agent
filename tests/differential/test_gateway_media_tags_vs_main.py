"""Which `MEDIA:` tags in a reply send a file, against `main`'s `BasePlatformAdapter.extract_media` (harness item 17b):
a tag in prose sends its file; one in fenced code, a quoted line or a JSON string value is an example or stored
tool-result text and never does (`main` 3ccf4fdc6d #35695, e8827ef704 #34375: a model echoing a tool's JSON
re-sent stale files and the reply was mangled to `{"note": }`); a whole tag in inline code whose file may be sent is
a directive (models write paths as code), an example path in inline code is not.

Each case runs on both sides over the same existing files; the delivered paths must be equal, and a JSON reply
whose tag is stored text keeps its words. Skipped unless `HERMES_BASELINE` is set.
"""

from pathlib import Path

import pytest
from baseline import requires_baseline, run_baseline

from hermes.core.home import Home
from hermes.core.media_delivery import Policy
from hermes.gateway.inbound import media

_CODE = r"""
import json, sys
from gateway.platforms.base import BasePlatformAdapter
out = []
for text in json.load(sys.stdin):
    found, cleaned = BasePlatformAdapter.extract_media(text)
    out.append([[path for path, _voice in found], cleaned])
print(json.dumps(out))
"""


def _cases(chart: Path, notes: Path) -> dict[str, str]:
    return {
        "plain line": f"Here it is.\nMEDIA:{chart}",
        "fenced code": f"Example:\n```\nMEDIA:{chart}\n```\nDone.",
        "whole tag in inline code, file exists": f"Sent `MEDIA:{chart}` for you.",
        "whole tag in inline code, no such file": "Write `MEDIA:/nowhere/example.png` to attach.",
        "quoted line": f"> MEDIA:{chart}\nThat is what it said.",
        "JSON string value": f'The tool returned {{"note": "MEDIA:{chart}"}} earlier.',
        "JSON array value": f'["MEDIA:{notes}", "other"]',
        "two tags": f"MEDIA:{chart}\nMEDIA:{notes}",
        "backticked path": f"MEDIA: `{chart}`",
    }


@requires_baseline
@pytest.mark.platforms("posix")
def test_the_same_tags_send_files_as_in_main(tmp_path: Path) -> None:
    chart, notes = tmp_path / "chart.png", tmp_path / "notes.txt"
    chart.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 32)
    notes.write_text("notes\n")
    cases = _cases(chart, notes)
    theirs = dict(zip(cases, run_baseline(_CODE, list(cases.values())), strict=True))
    home = Home.at(tmp_path / "home")
    for name, text in cases.items():
        found, cleaned = media.directives(text, home=home, policy=Policy())
        assert [str(d.path) for d in found] == theirs[name][0], name
        if not found:
            assert cleaned == text, name   # nothing sent: the words stand (main's `{"note": }` bug is not ours)

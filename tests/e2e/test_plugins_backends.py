"""A plugin that declares a backend for a family this build does not open to plugins (web search, image, speech)
is refused with the reason, as the SDK promises, through the real `hermes`: validate fails on it, the listing says
why, and enabling it is refused. A memory backend, the family that is bound, validates."""

import json
from pathlib import Path

import pytest
from tests.e2e.test_plugins_cli import run

MANIFEST = """\
[plugin]
id = "{id}"
name = "Painter"
version = "1.0.0"
api = 1

[[backend]]
family = "{family}"
name = "painter"
label = "Painter"
factory = "code:open"
"""


def _plugin(root: Path, plugin_id: str, family: str) -> Path:
    folder = root / plugin_id
    folder.mkdir(parents=True)
    (folder / "plugin.toml").write_text(MANIFEST.format(id=plugin_id, family=family))
    (folder / "code.py").write_text("def open(plugin):\n    return object()\n")
    return folder


@pytest.mark.parametrize("family", ["image", "web_search", "speech"])
def test_an_unbound_backend_family_is_refused_with_the_reason(tmp_path: Path, family: str) -> None:
    home = tmp_path / "home"
    folder = _plugin(home / "plugins", "painter", family)
    reason = (f"backend 'painter' ({family}): this Hermes lets plugins provide only browser_page, delegation, memory, "
              "terminal backends so far")
    checked = run(home, "plugins", "validate", str(folder))
    assert checked.returncode == 1 and f"✗ backend — {reason}" in checked.stdout
    row = next(r for r in json.loads(run(home, "plugins", "list", "--json").stdout) if r["name"] == "painter")
    assert row["status"] == "invalid" and reason in row["description"]
    enabled = run(home, "plugins", "enable", "painter")
    assert enabled.returncode == 1 and reason in enabled.stdout


def test_a_memory_backend_validates(tmp_path: Path) -> None:
    folder = _plugin(tmp_path, "notes", "memory")
    checked = run(tmp_path / "home", "plugins", "validate", str(folder))
    assert checked.returncode == 0, checked.stdout

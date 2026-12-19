"""Skills from a site's `/.well-known/skills/index.json`, differential: a loopback site serves the same index
to `main` and to this tree (`HERMES_ALLOW_PRIVATE_URLS=1` in both, as a user's own intranet site needs).

`hermes skills search <site> --json` lists the index's skills alike; `hermes skills install` of the recorded
identifier (`well-known:<base>/<skill>`), of the skill's URL under `/.well-known/skills/`, and of
`<base>/index.json#<skill>` all fetch every file the index lists and write the same files and the same lock
row (identifier, source, trust, content hash, metadata, files); a file path that leaves the skill is refused by
both with nothing installed.
"""

import json
import subprocess
import sys
import threading
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main

NEW = Path(sys.executable).parent / "hermes"
pytestmark = requires_main
SKILL = "---\nname: demo\ndescription: A demo skill served from a well-known index\n---\n\n# Demo\n\nSay hello.\n"


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return None


@pytest.fixture
def site(tmp_path: Path) -> Iterator[str]:
    root = tmp_path / "site" / ".well-known" / "skills"
    (root / "demo" / "references").mkdir(parents=True)
    (root / "demo" / "SKILL.md").write_text(SKILL)
    (root / "demo" / "references" / "notes.md").write_text("Notes for the demo.\n")
    (root / "escape").mkdir()
    (root / "escape" / "SKILL.md").write_text(SKILL.replace("demo", "escape"))
    index = {"skills": [
        {"name": "demo", "description": "A demo skill", "files": ["SKILL.md", "references/notes.md"]},
        {"name": "escape", "description": "Leaves its folder", "files": ["SKILL.md", "../demo/SKILL.md"]}]}
    (root / "index.json").write_text(json.dumps(index))
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(tmp_path / "site")))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()
    thread.join()


def run(side: str, home: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    # Both read the official repository's live optional skills from the same fresh cache, never from GitHub.
    live = home / "skills" / ".hub" / "index-cache" / "official_optional_dirs.json"
    live.parent.mkdir(parents=True, exist_ok=True)
    if not live.exists():
        live.write_text('{"zz-none/unrelated": true}')
    env = {"NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC", "PATH": "/usr/bin:/bin",
           "HOME": str(home.parent / "u"), "HERMES_HOME": str(home), "HERMES_ALLOW_PRIVATE_URLS": "1",
           "COLUMNS": "200"}
    if side == "ours":
        command, cwd = [str(NEW), *argv], Path(__file__).resolve().parents[2]
    else:
        base = environment()
        env |= {k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")}
        command, cwd = [str(hermes()), *argv], CHECKOUT
    return subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=180, check=False)


def installed(home: Path) -> tuple[dict, dict[str, bytes]]:
    lock = home / "skills" / ".hub" / "lock.json"
    rows = json.loads(lock.read_text())["installed"] if lock.exists() else {}
    kept = ("identifier", "source", "trust_level", "content_hash", "install_path", "metadata", "files")
    folder = home / "skills" / "demo"
    files = {str(p.relative_to(folder)): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()} \
        if folder.is_dir() else {}
    return {name: {k: row.get(k) for k in kept} for name, row in rows.items()}, files


def test_search_lists_the_sites_index_as_main_does(site: str, tmp_path: Path) -> None:
    out = {side: run(side, tmp_path / side, "skills", "search", site, "--json") for side in ("main", "ours")}
    assert out["main"].returncode == out["ours"].returncode == 0, out["ours"].stderr
    rows = json.loads(out["main"].stdout)
    assert [r["identifier"] for r in rows] == [f"well-known:{site}/.well-known/skills/demo",
                                               f"well-known:{site}/.well-known/skills/escape"]
    assert json.loads(out["ours"].stdout) == rows


@pytest.mark.parametrize("form", ["recorded", "url", "fragment"])
def test_install_writes_every_listed_file_and_mains_lock_row(site: str, tmp_path: Path, form: str) -> None:
    identifier = {"recorded": f"well-known:{site}/.well-known/skills/demo",
                  "url": f"{site}/.well-known/skills/demo/SKILL.md",
                  "fragment": f"{site}/.well-known/skills/index.json#demo"}[form]
    seen = {}
    for side in ("main", "ours"):
        done = run(side, tmp_path / side, "skills", "install", identifier, "--yes")
        assert done.returncode == 0, side + done.stdout + done.stderr
        seen[side] = installed(tmp_path / side)
    rows, files = seen["main"]
    assert rows["demo"]["source"] == "well-known" and set(files) == {"SKILL.md", "references/notes.md"}
    assert seen["ours"] == seen["main"]


def test_a_listed_path_that_leaves_the_skill_is_refused(site: str, tmp_path: Path) -> None:
    for side in ("main", "ours"):
        run(side, tmp_path / side, "skills", "install", f"well-known:{site}/.well-known/skills/escape", "--yes")
        rows, _ = installed(tmp_path / side)
        assert rows == {} and not (tmp_path / side / "skills" / "escape").exists(), side

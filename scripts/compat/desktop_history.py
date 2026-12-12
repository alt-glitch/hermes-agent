"""Run Electron on disposable copies of existing homes, with only loopback networking.

Build the desktop and renderer first. Each argument is one offline, redacted Hermes home.
The test reopens an existing conversation, changes the provider to a local stand-in, exercises
approval and image input, and reopens the same conversation after restart in both shells.
All logs, snapshots and requests stay in the temporary directory.
"""

import argparse
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

from homes import loopback_only
from ruamel.yaml import YAML

REPO = Path(__file__).resolve().parents[2]


def stage(source: Path, target: Path) -> None:
    """Preserve history and profile data. Omit credentials, links and executable extensions."""
    target.mkdir(mode=0o700)
    for name in ("state.db", "state.db-wal", "state.db-journal", "config.yaml"):
        origin = source / name
        if not origin.is_symlink() and origin.is_file():
            shutil.copyfile(origin, target / name)
    # Choose by structure, keeping all personal text out of the test source and terminal.
    with closing(sqlite3.connect((target / "state.db").as_uri() + "?mode=rw", uri=True)) as db, db:
        row = db.execute("""
            SELECT id FROM sessions s
            WHERE source IN ('local','cli','tui','desktop','cron') AND archived=0
              AND title IS NOT NULL AND parent_session_id IS NULL AND message_count BETWEEN 2 AND 120
              AND EXISTS (SELECT 1 FROM messages m WHERE m.session_id=s.id AND m.active
                          AND m.role='assistant' AND length(m.content)>30)
              AND NOT EXISTS (SELECT 1 FROM sessions c WHERE c.parent_session_id=s.id AND c.source!='subagent')
              AND EXISTS (SELECT 1 FROM messages m WHERE m.session_id=s.id AND m.active AND m.role='user')
            ORDER BY source='cron', message_count, started_at DESC LIMIT 1
        """).fetchone()
        if not row:
            raise ValueError("no independent conversation available in this fixture")
        db.execute("""UPDATE sessions SET title='Picked up history', pinned=1, hidden=0, title_source='user',
                      billing_provider='custom',
                      cwd=?, billing_base_url=NULL WHERE id=?""", (str(target.parent), row[0]))
    config = target / "config.yaml"
    yaml = YAML(typ="safe")
    yaml.default_flow_style = False
    data = yaml.load(config) or {}
    # World supplies its local provider and test key. Keep presentation preferences only.
    preferences = {key: data[key] for key in ("display", "theme", "ui") if key in data}
    with config.open("w") as stream:
        if preferences:
            yaml.dump(preferences, stream)


def exercise(source: Path) -> bool:
    with tempfile.TemporaryDirectory(prefix="hermes-history-") as folder:
        root = Path(folder)
        copy = root / "staged"
        stage(source, copy)
        user = root / "user"
        user.mkdir()
        env = {"PATH": os.environ["PATH"], "HOME": str(user), "TMPDIR": folder, "LANG": "C.UTF-8",
               "HERMES_NO_UPDATE_CHECK": "1", "DESKTOP_UI_STAGED_HISTORY": str(copy),
               "DESKTOP_TEST_TMP": folder, "DESKTOP_UI_TEST_TMP": folder}
        with (root / "output").open("wb") as log:
            result = subprocess.run([*loopback_only(), "xvfb-run", "-a", "bun", "--no-install", "test",
                                     "--timeout", "120000", "tests/e2e/flows.e2e.test.ts", "-t", "pick up history"],
                                    cwd=REPO / "apps/desktop/src", env=env, stdout=log, stderr=log, timeout=300)
        lines = (root / "output").read_text(errors="replace").splitlines()
        for line in lines:
            if line.startswith(("(pass) ", "(fail) ")) and "pick up history" in line:
                print(line.split(" [")[0])
        if result.returncode:
            failures = sorted(set(re.findall(r"(?:flows.e2e.test|world)\.ts:\d+", "\n".join(lines))))
            print("Failed at", ", ".join(failures) or "startup")
        return result.returncode == 0 and sum(line.startswith("(pass) ") for line in lines) == 2


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("homes", nargs="+", type=Path)
    args = parser.parse_args()
    results = []
    for index, source in enumerate(args.homes, 1):
        print(f"Profile {index}/{len(args.homes)}", flush=True)
        results.append(exercise(source.resolve(strict=True)))
    return int(not all(results))


if __name__ == "__main__":
    raise SystemExit(main())

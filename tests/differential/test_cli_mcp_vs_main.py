"""Manage a real stdio server on two fresh profiles, comparing every command's output and status."""

import json
import re
import subprocess
import sys
from pathlib import Path

from main_tree import hermes, launcher, requires_main

from hermes.core.config.store import ConfigStore

pytestmark = requires_main
SERVER = Path(__file__).resolve().parents[1] / "integration" / "mcp_servers" / "server.py"


def _run(root: Path, side: str, argv: list[str], answer: str = "") -> tuple[int, str, str]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root / "user"), "TZ": "UTC", "NO_COLOR": "1", "COLUMNS": "100"}
    if side == "main":
        exe = [str(launcher()), str(hermes())]
        env.update(BENCH_HOME=str(root / "home"), BENCH_CWD=str(root))
    else:
        exe = [str(Path(sys.executable).with_name("hermes"))]
        env.update(HERMES_HOME=str(root / "home"))
    done = subprocess.run([*exe, "mcp", *argv], cwd=root, capture_output=True, text=True, env=env,
                          input=answer, timeout=120)
    shown = re.sub(r"Connected \(\d+ms\)", "Connected (TIME)", done.stdout.replace(str(root), "$ROOT"))
    return done.returncode, shown, done.stderr.replace(str(root), "$ROOT")


def test_manage_and_probe(tmp_path: Path) -> None:
    roots = {side: tmp_path / side for side in ("main", "new")}
    servers = {"one": {"command": sys.executable, "args": [str(SERVER)], "tools": {"include": ["echo"]}},
               "site": {"url": "https://example.invalid/mcp", "enabled": False}}
    for root in roots.values():
        for folder in ("home", "user"):
            (root / folder).mkdir(parents=True)
        (root / "home/config.yaml").write_text(json.dumps({"_config_version": 57, "mcp_servers": servers}))
    steps = [
        (["ls", "--json"], ""), (["get", "one"], ""), (["get", "site", "--json"], ""),
        (["get", "missing"], ""), (["test", "missing"], ""), (["test", "one"], ""),
        (["get", "one", "--probe", "--json"], ""), (["disable", "one"], ""), (["enable", "site"], ""),
        (["list", "--json"], ""), (["disable", "missing"], ""), (["logout"], ""), (["logout", "one"], ""),
        (["logout", "--all"], ""), (["rm", "site"], "n\n"), (["remove", "site"], "y\n"),
        (["remove", "missing"], ""), (["list", "--json"], "")]
    mismatches = []
    for argv, answer in steps:
        before, after = [_run(root, side, argv, answer) for side, root in roots.items()]
        if before != after:
            mismatches.append((argv, before, after))
    assert not mismatches, "\n".join(repr(row) for row in mismatches)
    before, after = [ConfigStore(root / "home").user().get("mcp_servers") for root in roots.values()]
    assert before == after


def test_legacy_disabled_server_keeps_its_backup(tmp_path: Path) -> None:
    # As test_cli_config_write_vs_main: the rewrite announces the upgrade and the exact recovery path.
    seed = b"_config_version: 57\nmcp_servers:\n  site:\n    url: https://example.invalid/mcp\n    disabled: true\n"
    for side in ("main", "new"):
        root = tmp_path / side
        home = root / "home"
        for directory in (home, root / "user"):
            directory.mkdir(parents=True)
        (home / "config.yaml").write_bytes(seed)
        code, output, err = _run(root, side, ["ls", "--json"])
        assert code == 0 and json.loads(output) == [
            {"name": "site", "transport": "http", "target": "https://example.invalid/mcp", "enabled": False}]
        backup, = home.glob("config.yaml.bak-*")
        assert re.fullmatch(r"config\.yaml\.bak-\d{8}T\d{6}Z", backup.name)
        assert backup.read_bytes() == seed
        assert ConfigStore(home).user()["mcp_servers"]["site"] == {"url": "https://example.invalid/mcp",
                                                                   "enabled": False}
        notice = ("Upgraded $ROOT/home/config.yaml from version 57 to version 57; "
                  f"the previous file is kept as {backup.name}.\n")
        assert err == (notice if side == "new" else "")
        assert _run(root, side, ["ls", "--json"]) == (0, output, "")
        assert list(home.glob("config.yaml.bak-*")) == [backup]


def test_discover_before_saving_a_local_server(tmp_path: Path) -> None:
    roots = {side: tmp_path / side for side in ("main", "new")}
    for root in roots.values():
        for folder in ("home", "user"):
            (root / folder).mkdir(parents=True)
        (root / "home/config.yaml").write_text("_config_version: 57\n")
    launch = [sys.executable, str(SERVER)]
    for argv, answer in [
        (["add", "one", "--", *launch], "n\n"),
        (["add", "one", "--command", sys.executable, "--env", "AREA=dev", "--args", str(SERVER)], "y\n"),
        (["add", "one", "--", *launch], "n\n"),
        (["config", "one"], ""),
        (["get", "one", "--json"], ""),
    ]:
        before, after = [_run(root, side, argv, answer) for side, root in roots.items()]
        assert before == after, (argv, before, after)
    before, after = [ConfigStore(root / "home").user().get("mcp_servers") for root in roots.values()]
    assert before == after == {"one": {"command": sys.executable, "args": [str(SERVER)], "env": {"AREA": "dev"},
                                       "enabled": True}}

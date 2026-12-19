"""`hermes gateway migrate-legacy` (the pre-rename `hermes.service` units), and start at login as Hermes Desktop
drives it: `hermes gateway service-status --json`, `hermes gateway install
--decline`, `hermes gateway uninstall --keep-running` and `--decline`, run by both executables against a
stand-in `systemctl` (first on PATH; it records its calls, answers `is-system-running` and `is-enabled` from a
state file, and can be told to fail or to ignore `disable`).

Each case runs on both sides from the same start (a fresh home, or one where `gateway install` left an
enabled or a disabled unit); every compared step's stdout, stderr and exit code must be equal, and so must the
recorded `gateway.service_install_choice`, whether the unit file is still there, and whether the stand-in was
left enabled. `--profile default` is the desktop's form.
"""

import hashlib
import re
import sys
from pathlib import Path

import pytest
from cli_pair import Ran, run, tree
from main_tree import requires_main
from ruamel.yaml import YAML

pytestmark = [requires_main, pytest.mark.skipif(not sys.platform.startswith("linux"), reason="systemd")]

FAKE = """#!/bin/sh
state="{state}"
echo "$@" >> "$state/calls.log"
case "$*" in
  *is-system-running*) echo running; exit 0 ;;
  *is-enabled*)
    if [ -f "$state/probe-fails" ]; then echo "Failed to connect to bus: No medium found" >&2; exit 4; fi
    if [ -f "$state/enabled" ]; then echo enabled; exit 0; fi
    echo disabled; exit 1 ;;
  *" enable "*) touch "$state/enabled"; exit 0 ;;
  *" stop "*) [ -f "$state/stop-fails" ] && exit 1; exit 0 ;;
  *" disable "*) [ -f "$state/disable-fails" ] && exit 5; [ -f "$state/stubborn" ] || rm -f "$state/enabled"; exit 0 ;;
  *is-active*) exit 3 ;;
esac
exit 0
"""


def _environ(root: Path) -> dict[str, str]:
    state = root / "state"
    bin_dir = root / "bin"
    for folder in (state, bin_dir, root / "config"):
        folder.mkdir(parents=True, exist_ok=True)
    tool = bin_dir / "systemctl"
    tool.write_text(FAKE.format(state=state))
    tool.chmod(0o755)
    return {"PATH": f"{bin_dir}:/usr/bin:/bin", "XDG_CONFIG_HOME": str(root / "config")}


_UNIT = re.compile(r"hermes-gateway-[0-9a-f]{8}")
"""A unit's name carries a digest of its home's path, which differs between the two sides' roots."""


def _unit(root: Path) -> None:
    """The user unit `gateway install` would leave for this home (both name a home outside the default by the
    first 8 hex digits of its path's SHA-256); written directly, since `main` refuses to install a unit for a
    home under a temporary directory."""
    home = (root / "h").resolve()
    home.mkdir(parents=True, exist_ok=True)
    name = f"hermes-gateway-{hashlib.sha256(str(home).encode()).hexdigest()[:8]}.service"
    folder = root / "config" / "systemd" / "user"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(f'[Service]\nEnvironment="HERMES_HOME={home}"\nExecStart=/bin/true\n')


def _units(root: Path) -> list[str]:
    folder = root / "config" / "systemd" / "user"
    return sorted(p.name.split("-", 2)[0] for p in folder.glob("*.service")) if folder.is_dir() else []


def _after(root: Path) -> tuple[object, list[str], bool]:
    config = root / "h" / "config.yaml"
    data = YAML(typ="safe").load(config.read_text()) if config.exists() else None
    gateway = data.get("gateway") if isinstance(data, dict) else None
    choice = gateway.get("service_install_choice") if isinstance(gateway, dict) else None
    return choice, _units(root), (root / "state" / "enabled").exists()


SETUPS = {
    "fresh": [],
    "enabled": ["@unit", "@enabled"],
    "disabled": ["@unit"],
}
CASES: dict[str, tuple[str, list[str], dict[str, str]]] = {
    # (setup, steps, extra environment); a step is the arguments after `hermes gateway`, `@x` touches the
    # stand-in's state/x (`@unit` writes the unit file), `-p` steps run as `--profile default`.
    "fresh": ("fresh", ["service-status --json", "service-status", "install --decline", "service-status --json",
                        "-p service-status --json"], {}),
    "enabled": ("enabled", ["service-status --json", "install --decline", "service-status --json"], {}),
    "disabled": ("disabled", ["service-status --json", "install --decline"], {}),
    "keep-running": ("enabled", ["uninstall --keep-running", "service-status --json",
                                 "uninstall --decline --keep-running", "service-status --json"], {}),
    "decline-uninstall": ("enabled", ["uninstall --decline", "service-status --json"], {}),
    "stubborn": ("enabled", ["@stubborn", "uninstall --keep-running", "uninstall --decline", "service-status --json"],
                 {}),
    "probe-fails": ("enabled", ["@probe-fails", "service-status --json", "install --decline",
                                "uninstall --keep-running"], {}),
    "managed": ("fresh", ["service-status --json", "install --decline", "uninstall --keep-running"],
                {"HERMES_MANAGED": "homebrew"}),
}


def _side(tmp_path: Path, side: str, setup: str, steps: list[str], extra: dict[str, str]) -> tuple[list[Ran],
                                                                                                     object]:
    root = tmp_path / side
    environ = _environ(root)
    for step in SETUPS[setup]:
        _do(root, side, step, environ)
    environ |= extra
    ran = [done for step in steps if (done := _do(root, side, step, environ)) is not None]
    return ran, _after(root)


def _do(root: Path, side: str, step: str, environ: dict[str, str]) -> Ran | None:
    if step == "@unit":
        _unit(root)
        return None
    if step.startswith("@"):
        (root / "state" / step[1:]).touch()
        return None
    argv = step.split()
    argv = ["--profile", "default", "gateway", *argv[1:]] if argv[0] == "-p" else ["gateway", *argv]
    done = run(side, argv, root, environ)
    return done._replace(out=_UNIT.sub("hermes-gateway-<hash>", done.out))


@pytest.mark.parametrize("case", list(CASES))
def test_start_at_login_matches_main(tmp_path: Path, case: str) -> None:
    setup, steps, extra = CASES[case]
    old, old_after = _side(tmp_path, "main", setup, steps, extra)
    new, new_after = _side(tmp_path, "new", setup, steps, extra)
    compared = [step for step in steps if not step.startswith("@")]
    for step, theirs, ours in zip(compared, old, new, strict=True):
        assert ours == theirs, f"hermes gateway {step}"
    assert new_after == old_after


def test_status_without_systemctl_is_unsupported(tmp_path: Path) -> None:
    """No `systemctl` to run: no service backend, so not available, reason `unsupported`, exit 0 (`main`'s
    `supports_systemd_services`: `shutil.which("systemctl") is None`). Only this tree runs: `main`'s activated
    install puts the system's own directories back on PATH, where this host's systemctl is."""
    root = tmp_path / "new"
    tools = root / "tools"      # what the launcher needs, and no systemctl
    tools.mkdir(parents=True)
    for name in ("env", "sh", "dirname", "realpath"):
        (tools / name).symlink_to(f"/usr/bin/{name}")
    done = run("new", ["gateway", "service-status", "--json"], root, {"PATH": str(tools)})
    assert done == Ran('{"available":false,"backend":null,"choice":null,"enabled":false,"installed":false,'
                       '"managed":false,"reason":"unsupported"}\n', "", 0)


LEGACY = "[Service]\nExecStart=/usr/bin/python3 -m hermes_cli.main gateway run --replace\n"
THIRD_PARTY = "[Service]\nExecStart=/opt/hermes-mail/bin/hermesd --serve\n"
LEGACY_CASES: dict[str, tuple[str | None, list[str]]] = {
    # (the user unit hermes.service's text, or none; steps: arguments after `hermes gateway`, `<<x` feeds
    # stdin, `@x` touches the stand-in's state/x)
    "none": (None, ["migrate-legacy", "migrate-legacy --dry-run -y"]),
    "third-party": (THIRD_PARTY, ["migrate-legacy -y"]),
    "dry-run": (LEGACY, ["migrate-legacy --dry-run", "migrate-legacy <<n"]),
    "answer-default": (LEGACY, ["migrate-legacy <<", "migrate-legacy"]),
    "yes": (LEGACY, ["migrate-legacy -y"]),
    "stop-fails": (LEGACY, ["@stop-fails", "migrate-legacy -y"]),
    "disable-fails": (LEGACY, ["@disable-fails", "migrate-legacy <<y"]),
}


def _legacy_side(tmp_path: Path, side: str, unit: str | None, steps: list[str]) -> tuple[list[Ran], object]:
    root = tmp_path / side
    environ = _environ(root)
    folder = root / "config" / "systemd" / "user"
    folder.mkdir(parents=True, exist_ok=True)
    if unit is not None:
        (folder / "hermes.service").write_text(unit)
    ran = []
    for step in steps:
        if step.startswith("@"):
            (root / "state" / step[1:]).touch()
            continue
        line, marker, stdin = step.partition(" <<")
        ran.append(run(side, ["gateway", *line.split()], root, environ, stdin=stdin if marker else None))
    log = root / "state" / "calls.log"
    calls = [c for c in log.read_text().splitlines() if "is-system-running" not in c] if log.exists() else []
    return ran, ((folder / "hermes.service").exists(), calls)


@pytest.mark.parametrize("case", list(LEGACY_CASES))
def test_migrate_legacy_matches_main(tmp_path: Path, case: str) -> None:
    unit, steps = LEGACY_CASES[case]
    old, old_after = _legacy_side(tmp_path, "main", unit, steps)
    new, new_after = _legacy_side(tmp_path, "new", unit, steps)
    compared = [step for step in steps if not step.startswith("@")]
    for step, theirs, ours in zip(compared, old, new, strict=True):
        assert ours == theirs, f"hermes gateway {step}"
    assert new_after == old_after


@pytest.mark.parametrize("config", ["_config_version: 5\nmodel: old/model\n", "model: [unclosed\n"],
                         ids=["older-version", "unparsable"])
def test_status_changes_nothing_in_the_home(tmp_path: Path, config: str) -> None:
    """The desktop polls `service-status`: this tree leaves the home exactly as it was, with a config.yaml from an
    older version (no upgrade written) or one that does not parse, and answers as main does. (main itself is
    not read-only here: its start-up makes logs/ and other folders in the home.)"""
    results = []
    for side in ("main", "new"):
        root = tmp_path / side
        environ = _environ(root)
        (root / "h").mkdir(parents=True)
        (root / "h" / "config.yaml").write_text(config)
        before = tree(root / "h")
        results.append(run(side, ["gateway", "service-status", "--json"], root, environ))
        if side == "new":
            assert tree(root / "h") == before
    assert results[1] == results[0]

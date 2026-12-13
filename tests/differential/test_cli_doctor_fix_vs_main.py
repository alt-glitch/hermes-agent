"""`hermes doctor --fix`, differential: generated homes through main and through this build, each on its own
copy. A home missing `.env` and config.yaml (fresh, or with only one of them), root-level `provider`/`base_url`
that belong under `model:` (with `model:` a mapping, a bare model name, or absent), a `HERMES_MAX_ITERATIONS` in
`.env` that shadows `agent.max_turns`, and a config stamped by a newer build (warned, never rewritten).

Compared: every doctor section that describes the home (the sections about each install's own packages, launcher
and tool registry are left out, as in the plain doctor comparison), the number of repairs the summary counts, and
what `--fix` leaves in config.yaml and `.env` (bytes and mode; a config.yaml seeded from the install's own
`cli-config.yaml.example` compares as that copy, since this tree's example drops one line about the deleted batch
runner). The launcher `~/.local/bin/hermes` is present on both sides, so neither repairs it.

Modes: a file `--fix` creates must have main's mode. An existing config.yaml that `main` rewrites is narrowed to
0600 by `main`'s save, where this tree's `ConfigStore` keeps an existing file's mode (a group-shared home stays
shared; REASONS.md row "config.yaml written over an existing file"); the test asserts exactly that difference.
"""

import re
import shutil
import stat
from pathlib import Path

import pytest
from cli_pair import REPO, run
from main_tree import CHECKOUT, requires_main
from test_cli_status_vs_main import doctor_sections

pytestmark = requires_main

HOMES: dict[str, dict[str, str]] = {
    "fresh": {},
    "env-only": {".env": "FOO=bar\n"},
    "config-only": {"config.yaml": "model:\n  default: gpt-5\n"},
    "stale-root-keys": {"config.yaml": "provider: openrouter\nbase_url: https://openrouter.ai/api/v1\n"
                                       "model:\n  default: anthropic/claude-sonnet-4\n", ".env": ""},
    "stale-root-bare-model": {"config.yaml": "# mine\nprovider: custom\nmodel: qwen3\nagent:\n  max_turns: 40\n",
                              ".env": ""},
    "stale-root-model-wins": {"config.yaml": "base_url: http://a/v1\nmodel:\n  default: m\n  base_url: http://b/v1\n",
                              ".env": ""},
    "iterations-ghost": {"config.yaml": "agent:\n  max_turns: 60\n",
                         ".env": "OPENROUTER_API_KEY=sk-or-x\nHERMES_MAX_ITERATIONS=90\nFOO=1\n"},
    "iterations-agree": {"config.yaml": "agent:\n  max_turns: 90\n", ".env": "HERMES_MAX_ITERATIONS=90\n"},
    "newer-stamp": {"config.yaml": "_config_version: 99\nmodel:\n  default: gpt-5\n", ".env": ""},
}
_FIXED = re.compile(r"Fixed (\d+) issue\(s\)\.")


def _seed(root: Path, files: dict[str, str]) -> Path:
    (root / "h").mkdir(parents=True)
    launcher = root / "u" / ".local" / "bin"
    launcher.mkdir(parents=True)
    (launcher / "hermes").write_text("#!/bin/sh\n")
    (root / "bin").mkdir()
    for tool in ("realpath", "dirname"):
        (root / "bin" / tool).symlink_to(shutil.which(tool) or tool)
    for name, text in files.items():
        (root / "h" / name).write_text(text)
        (root / "h" / name).chmod(0o664)
    return root


def _left(home: Path, side: str) -> dict[str, tuple[bytes, int] | None]:
    example = ((CHECKOUT if side == "main" else REPO) / "cli-config.yaml.example").read_bytes()
    left: dict[str, tuple[bytes, int] | None] = {}
    for name in ("config.yaml", ".env"):
        path = home / name
        data = path.read_bytes() if path.exists() else None
        left[name] = None if data is None else (b"<cli-config.yaml.example>" if data == example else data,
                                                stat.S_IMODE(path.stat().st_mode))
    return left


def _modes(left: dict[str, tuple[bytes, int] | None]) -> dict[str, int | None]:
    return {name: None if kept is None else kept[1] for name, kept in left.items()}


@pytest.mark.parametrize("name", list(HOMES))
def test_doctor_fix_matches_main(name: str, tmp_path: Path) -> None:
    results = []
    for side in ("main", "new"):
        root = _seed(tmp_path / side, HOMES[name])
        path = {"PATH": f"{root / 'u' / '.local' / 'bin'}:{root / 'bin'}"}
        ran = run(side, ["doctor", "--fix"], root, path, timeout=300)
        assert ran.code in (0, 1), ran.err
        fixed = _FIXED.search(ran.out)
        left = _left(root / "h", side)
        results.append((doctor_sections(ran.out), fixed and fixed[1],
                        {k: None if v is None else v[0] for k, v in left.items()}, _modes(left)))
    (*theirs, main_modes), (*ours, new_modes) = results
    assert ours == theirs
    for file, mode in new_modes.items():
        if file in HOMES[name]:
            assert mode == 0o664, f"{file}: an existing file keeps its mode"
            assert main_modes[file] in (0o664, 0o600 if file == "config.yaml" else 0o664), file
        else:
            assert mode == main_modes[file], f"{file}: a created file has main's mode"


def test_fix_under_ignore_user_config_matches_main(tmp_path: Path) -> None:
    """`--ignore-user-config`: config.yaml is not read and nothing may change it."""
    files = HOMES["stale-root-keys"]
    results = []
    for side in ("main", "new"):
        root = _seed(tmp_path / side, files)
        path = {"PATH": f"{root / 'u' / '.local' / 'bin'}:{root / 'bin'}"}
        ran = run(side, ["--ignore-user-config", "doctor", "--fix"], root, path, timeout=300)
        assert ran.code in (0, 1), ran.err
        fixed = _FIXED.search(ran.out)
        left = _left(root / "h", side)
        results.append((doctor_sections(ran.out), fixed and fixed[1], {k: v and v[0] for k, v in left.items()}))
    assert results[1] == results[0]
    assert results[1][2]["config.yaml"] == files["config.yaml"].encode()


def test_doctor_without_fix_leaves_the_repairable_home_as_it_was(tmp_path: Path) -> None:
    root = _seed(tmp_path / "new", {"config.yaml": "provider: openrouter\nagent:\n  max_turns: 60\n",
                                    ".env": "HERMES_MAX_ITERATIONS=90\n"})
    before = _left(root / "h", "new")
    ran = run("new", ["doctor"], root, {"PATH": f"{root / 'u' / '.local' / 'bin'}:{root / 'bin'}"}, timeout=300)
    assert _left(root / "h", "new") == before
    assert "Tip: run 'hermes doctor --fix' to auto-fix what's possible." in ran.out

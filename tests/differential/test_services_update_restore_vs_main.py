"""After an update, what its own pre-update snapshots put back, against `main` (`_run_pre_update_backup`, then a
writer that damages the home, then `_restore_snapshot_safety_nets`): the same screen, the same jobs and the same
protected model settings, for the invoking home and each sibling profile.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import environment, launcher, requires_main

from hermes.core.config.store import ConfigStore
from hermes.services.update.backups import Mode, PreUpdate
from hermes.services.update.restore import restore

pytestmark = requires_main

# The writer that runs while the update moves the code: plain file edits, the same on both sides.
_DAMAGE = {
    "lost-jobs": """
p = home / "cron" / "jobs.json"; d = json.loads(p.read_text()); d["jobs"] = d["jobs"][:1]; p.write_text(json.dumps(d))
""",
    "prompts-named": """
p = home / "profiles" / "alpha" / "cron" / "jobs.json"; d = json.loads(p.read_text())
for j in d["jobs"]: j["prompt"] = j["name"]
p.write_text(json.dumps(d))
""",
    "model-rewritten": """
p = home / "config.yaml"
p.write_text("model:\\n  default: composer-pick\\n  provider: openrouter\\nagent:\\n  max_turns: 9\\n")
p = home / "profiles" / "beta" / "config.yaml"; p.write_text("model:\\n  provider: other\\n")
""",
    "sibling-jobs-and-home-key": """
p = home / "profiles" / "alpha" / "cron" / "jobs.json"; d = json.loads(p.read_text()); d["jobs"] = []
p.write_text(json.dumps(d))
p = home / "config.yaml"; p.write_text(p.read_text().replace("  api_key: sk-pinned\\n", ""))
""",
    "jobs-unreadable": """
(home / "cron" / "jobs.json").write_text("{not json")
""",
    "nothing": "",
}

_MAIN = """
import argparse, json, pathlib
from hermes_cli import update_cmd_maint, update_cmd_config
snapshot = update_cmd_maint._run_pre_update_backup(argparse.Namespace(no_backup=False, backup=False))
home = pathlib.Path({home!r})
{damage}
update_cmd_config._restore_snapshot_safety_nets(snapshot)
"""

_MASKS = ((re.compile(r"\d{8}-\d{6}-pre-update"), "<snapshot>"),)


def _jobs(*names: str, prompt: bool = True) -> str:
    return json.dumps({"jobs": [{"id": f"j{i}", "name": name, "schedule": "every 1h", "enabled": True,
                                 **({"prompt": f"do {name} carefully"} if prompt else {"no_agent": True})}
                                for i, name in enumerate(names)]})


def _home(user: Path) -> Path:
    home = user / ".hermes"
    for rel, text in {
        "config.yaml": "model:\n  default: pinned-model\n  provider: anthropic\n  api_key: sk-pinned\nmoa:\n"
                       "  enabled: true\n"
                       "  models: [a, b]\nagent:\n  max_turns: 9\n",
        "cron/jobs.json": _jobs("digest", "backup", "report"),
        "profiles/alpha/config.yaml": "model:\n  default: alpha-model\n",
        "profiles/alpha/cron/jobs.json": _jobs("one", "two"),
        "profiles/beta/config.yaml": "model:\n  provider: anthropic\n  base_url: https://example.invalid/v1\n",
    }.items():
        (home / rel).parent.mkdir(parents=True, exist_ok=True)
        (home / rel).write_text(text)
    return home


def _screen(text: str, user: Path) -> list[str]:
    text = text.replace(str(user), "<user>")
    for pattern, mask in _MASKS:
        text = pattern.sub(mask, text)
    return text.splitlines()


def _effective(home: Path, value: object) -> object:
    """A `${NAME}` the rewrite's config store left in config.yaml for a secret it keeps in `.env`, resolved: main
    writes the key inline, this tree beside it; both resolve to the same key."""
    if isinstance(value, str) and (named := re.fullmatch(r"\$\{(\w+)\}", value)):
        env = home / ".env"
        lines = env.read_text().splitlines() if env.exists() else []
        return next((line.split("=", 1)[1].strip().strip("'\"") for line in lines
                     if line.split("=", 1)[0].strip() == named[1]), value)
    return value


def _state(home: Path) -> dict[str, object]:
    """What the nets are about: each home's jobs (id, prompt) and its protected settings."""
    found: dict[str, object] = {}
    for where in (home, home / "profiles" / "alpha", home / "profiles" / "beta"):
        jobs = where / "cron" / "jobs.json"
        try:
            found[f"{where.name}/jobs"] = [(j["id"], j.get("prompt")) for j in json.loads(jobs.read_text())["jobs"]]
        except (OSError, ValueError):
            found[f"{where.name}/jobs"] = jobs.read_text() if jobs.exists() else None
        tree = ConfigStore(where).user()
        model = tree.get("model") if isinstance(tree.get("model"), dict) else {}
        found[f"{where.name}/config"] = ({k: _effective(where, model.get(k)) for k in
                                          ("provider", "default", "base_url", "api_key")}, tree.get("moa"))
    return found


@pytest.mark.parametrize("damage", list(_DAMAGE))
def test_what_the_update_puts_back_is_mains(tmp_path: Path, damage: str) -> None:
    main_user, ours_user = tmp_path / "main", tmp_path / "ours"
    main_home, home = _home(main_user), _home(ours_user)

    env = environment() | {"BENCH_HOME": str(main_home), "BENCH_CWD": str(main_user), "HOME": str(main_user),
                           "HERMES_HOME": str(main_home), "LC_ALL": "C.UTF-8", "NO_COLOR": "1", "TZ": "UTC"}
    script = _MAIN.format(home=str(main_home), damage=_DAMAGE[damage])
    done = subprocess.run([str(launcher()), "python", "-c", script], env=env, capture_output=True, text=True,
                          timeout=300, check=False)
    assert done.returncode == 0, done.stderr

    lines: list[str] = []
    backup = PreUpdate(home, home, Mode.QUICK, 5, {"HOME": str(ours_user)})
    backup.take(lines.append)
    # the same writer main's side ran, as a process of its own
    writer = f"import json, pathlib\nhome = pathlib.Path({str(home)!r})\n{_DAMAGE[damage]}"
    subprocess.run([sys.executable, "-I", "-c", writer], check=True, timeout=60)
    assert backup.saved is not None
    restore(home, home, backup.saved, lines.append)

    assert _screen("".join(f"{line}\n" for line in lines), ours_user) == _screen(done.stdout, main_user)
    assert _state(home) == _state(main_home)

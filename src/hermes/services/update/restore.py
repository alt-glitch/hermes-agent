"""After the new code answers: put back what this update's own pre-update snapshots prove was lost meanwhile.

`main`'s `_restore_snapshot_safety_nets` (update_cmd_config.py), for the invoking home and then every sibling
profile, each against the snapshot this update took of it (`backups.Saved`), never an older one:

- `cron/jobs.json` holding fewer jobs than the snapshot: the snapshot's file comes back (a migration left it
  valid but empty, `main` #34600; another writer replaced it with its own few jobs, #52144). A live file that
  cannot be read is left alone, so real damage still shows.
- agent jobs whose prompt is blank or collapsed to the job's own name while the count stayed the same: only
  that field comes back, from the snapshot job with the same id (#82990). Script jobs have no prompt.
- `model.provider`, `model.default`, `model.base_url`, `model.api_key` and the `moa` section changed or dropped
  from what the person had set: only those keys come back (#64160); everything else the update wrote stays.

Each net is best effort: one that fails never fails the update. Each restore is said as `main` says it.
"""

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.yaml import Document
from hermes.core.home import Home
from hermes.core.json import JsonValue
from hermes.services.backup.snapshot import FOLDER
from hermes.services.update.backups import Saved, siblings
from hermes.tools.scheduling.jobs import Jobs, Store, StoreError

Say = Callable[[str], None]

PROTECTED: Final = (("model", "provider"), ("model", "default"), ("model", "base_url"), ("model", "api_key"),
                    ("moa",))
_UNSET: Final = (None, "", {}, [])


def restore(root: Path, home: Path, saved: Saved, say: Say) -> None:
    """Run the three nets for `home` (against `saved.snapshot`), then for each sibling (against its own)."""
    nets = (_cron_jobs, _cron_prompts, _model_settings)
    # main's order: the invoking home's three nets, then each net's sweep over the sibling profiles
    steps = [(net, "", home, saved.snapshot) for net in nets]
    steps += [(net, name, path, saved.siblings.get(name)) for net in nets for name, path in siblings(root, home)]
    for net, name, path, snapshot in steps:
        if not snapshot:
            continue
        try:
            line = net(path, snapshot)
        except (OSError, StoreError, Unreadable, ValueError):  # a net that fails never fails the update
            continue
        if line:
            say("")
            say(f"  ⚠️  {f'Profile {name!r}: ' if name else ''}{line}")


def _snapshot_jobs(home: Path, snapshot: str) -> Jobs | None:
    path = home / FOLDER / snapshot / "cron" / "jobs.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except ValueError:
        return None
    entries = data.get("jobs") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        return None
    top = {k: v for k, v in data.items() if k not in ("jobs", "updated_at")} if isinstance(data, dict) else {}
    return Jobs(list(entries), top)


def _store(home: Path) -> Store:
    return Store(Home.at(home), lambda: datetime.now(UTC))


def _cron_jobs(home: Path, snapshot: str) -> str | None:
    before = _snapshot_jobs(home, snapshot)
    if before is None or not before.entries or not (home / "cron" / "jobs.json").is_file():
        return None
    with _store(home).editing() as live:  # an unreadable live file raises: left alone
        if len(live.entries) >= len(before.entries):
            return None
        live.entries, live.top, live.changed = before.entries, before.top, True
    return (f"cron/jobs.json lost jobs during this update — restored {len(before.entries)} job(s) "
            f"from pre-update snapshot {snapshot}.")


def _degraded(job: Mapping[str, JsonValue]) -> bool:
    if job.get("no_agent"):
        return False
    prompt = job.get("prompt")
    return not isinstance(prompt, str) or not prompt.strip() or prompt.strip() == str(job.get("name", "")).strip()


def _cron_prompts(home: Path, snapshot: str) -> str | None:
    before = _snapshot_jobs(home, snapshot)
    if before is None or not (home / "cron" / "jobs.json").is_file():
        return None
    prompts = {str(job.get("id", "")): job["prompt"] for job in before.records()
               if isinstance(job.get("prompt"), str) and str(job["prompt"]).strip()}
    restored = 0
    with _store(home).editing() as live:
        for job in live.records():
            if _degraded(job) and (prompt := prompts.get(str(job.get("id", "")))) is not None:
                job["prompt"] = prompt
                restored += 1
        live.changed = restored > 0
    if not restored:
        return None
    return (f"cron/jobs.json had agent-job prompt(s) replaced by the job name during this update — restored "
            f"{restored} prompt(s) from pre-update snapshot {snapshot}.")


def _at(tree: JsonValue, path: tuple[str, ...]) -> JsonValue:
    for key in path:
        if not isinstance(tree, dict):
            return None
        tree = tree.get(key)
    return tree


def _model_settings(home: Path, snapshot: str) -> str | None:
    path = home / FOLDER / snapshot / "config.yaml"
    if not path.is_file() or not (home / "config.yaml").is_file():
        return None
    before = Document(path.read_text(encoding="utf-8")).data
    store = ConfigStore(home)
    live = store.user()
    lost = [(p, value) for p in PROTECTED if (value := _at(before, p)) not in _UNSET and _at(live, p) != value]
    if not lost:
        return None
    store.update(lambda doc: [doc.set(p, value) for p, value in lost])
    keys = ", ".join(".".join(p) for p, _ in lost)
    return (f"config.yaml user model settings were rewritten during this update — restored {keys} "
            f"from pre-update snapshot {snapshot}.")


__all__ = ["PROTECTED", "restore"]

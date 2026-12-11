"""Run with `main`'s Python (cwd = main's checkout): print cron's features as JSON rows.

All from `main`'s own tables and functions: the cron tool's action tables (`_JOBLESS_ACTIONS`, `_JOB_ACTIONS`),
its schema (`CRONJOB_SCHEMA`: one `option:<name>` per property a job can carry; the schedule forms and the
delivery targets its descriptions quote), and `cron.jobs.parse_schedule` run on each quoted schedule form to get
its kind.
"""

import inspect
import json
import re
import sys
from pathlib import Path

_QUOTED = re.compile(r"(?<!\w)'([^']+?)'(?!\w)")
_EXPLICIT = re.compile(r"^[a-z_]+:-?\d")


def _at(obj: object, root: Path) -> str:
    target = inspect.unwrap(obj)  # type: ignore[arg-type]
    code = getattr(target, "__code__", None)
    if code is None:
        return ""
    return f"{Path(code.co_filename).resolve().relative_to(root).as_posix()}:{code.co_firstlineno}"


def _line_of(path: Path, needle: str, root: Path) -> str:
    for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if needle in text:
            return f"{path.relative_to(root).as_posix()}:{number}"
    return path.relative_to(root).as_posix()


def main() -> None:
    root = Path.cwd().resolve()
    import cron.jobs as jobs
    import cron.scheduler_delivery as delivery
    import tools.cronjob_tools as tool

    out: list[dict[str, str]] = []
    schema_file = root / "tools" / "cronjob_tools.py"
    for table in (tool._JOBLESS_ACTIONS, tool._JOB_ACTIONS):
        for action, handler in table.items():
            out.append({"id": f"tool:{action}", "label": f"cronjob_manage action={action}",
                        "where": _at(handler, root)})
    props = tool.CRONJOB_SCHEMA["parameters"]["properties"]
    for name, spec in props.items():
        if name in ("action", "job_id"):
            continue
        label = str(spec.get("description", "")).split(". ")[0]
        out.append({"id": f"option:{name}", "label": label, "where": _line_of(schema_file, f'"{name}": {{', root)})

    kinds: dict[str, str] = {}
    for sample in _QUOTED.findall(props["schedule"]["description"]):
        try:
            kind = jobs.parse_schedule(sample)["kind"]
        except ValueError:
            continue
        kinds.setdefault(kind, sample)
        out.append({"id": f"schedule:{kind}:{sample}", "label": f"schedule '{sample}' ({kind})",
                    "where": _at(jobs.parse_schedule, root)})
    for kind, sample in kinds.items():
        out.append({"id": f"schedule:{kind}", "label": f"{kind} schedules (e.g. '{sample}')",
                    "where": _at(jobs.parse_schedule, root)})

    resolver = _at(delivery._resolve_single_delivery_target, root)
    targets = {"origin": "the chat the job was created from (the default)",
               "<platform>": "a platform's home channel (deliver='slack')"}
    for quoted in _QUOTED.findall(props["deliver"]["description"]):
        for token in quoted.split(","):
            token = "<platform>:<chat_id>:<thread_id>" if _EXPLICIT.match(token) else token.strip()
            targets.setdefault(token, f"deliver='{quoted}'")
    for token, label in targets.items():
        out.append({"id": f"deliver:{token}", "label": label, "where": resolver})
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()

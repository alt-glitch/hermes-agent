"""Cron's features (`cron`): the cron tool's actions (`tool:create`), what a job can carry (`option:no_agent`),
schedule kinds and the forms the tool documents (`schedule:cron`, `schedule:cron:every monday 9am`), and delivery
targets (`deliver:origin`, `deliver:bot-chat:<profile>`). Not the `hermes cron` command paths (the `cli` surface).

`main` (`probes/main_cron.py`): its tool's action tables and schema, `parse_schedule` run on each schedule form the
schema quotes, and the delivery targets the `deliver` description quotes plus `origin` and a bare `<platform>`
(both handled in `_resolve_single_delivery_target`, not quoted). The rewrite: the same reads of its own copy of the
schema (`hermes/tools/specs/agent.json`); an option counts when the tool's code names it, an action when
`cronjob_manage` dispatches it, a schedule form when `hermes.tools.scheduling.schedule.parse` reads it as the same kind,
a delivery target when `hermes.cron.deliver._one` handles it (a literal token, the `:` split, the bare platform).
Least trusted: `deliver:*` on the rewrite (read from the branches of one function) and `option:*` (a name in the
code is not proof the option works).

Proofs: the comparison scripts in `tests/differential/test_cron_*_vs_main.py` and `tests/e2e/test_cron_*.py`:
each dict literal with an `action` proves `tool:<action>` and `option:<key>` for its keys; a `schedule` value proves
its form and kind; a `deliver` value proves its targets.
"""

import ast
import functools
import json
import re
from collections.abc import Sequence
from datetime import UTC
from pathlib import Path

from rows import Proofs, Row, Surface, run_in_main

_PROBES = Path(__file__).resolve().parents[1] / "probes"
SPEC = "src/hermes/tools/specs/agent.json"
TOOL = "src/hermes/tools/scheduling/tool"
DELIVER = "src/hermes/cron/deliver.py"
_WORDS = frozenset({"origin", "all", "local", "inbox", "bot-chat"})
_QUOTED = re.compile(r"(?<!\w)'([^']+?)'(?!\w)")


def _scratch() -> Path:
    return Path("/home/dev/workspaces/_refs/tmp/parity/main-probe")


@functools.cache
def _main(main: Path) -> tuple[Row, ...]:
    data = run_in_main(main, _PROBES / "main_cron.py", _scratch())
    assert isinstance(data, list)
    return tuple(Row("cron", r["id"], r["label"], r["where"]) for r in data)


def main_rows(main: Path) -> list[Row]:
    return list(_main(main))


def _kind(sample: str) -> str | None:
    from hermes.core.clock import Instant
    from hermes.tools.scheduling.schedule import ScheduleError, kind, parse

    try:
        return kind(parse(sample, UTC, Instant.now()))
    except (ScheduleError, ValueError):
        return None


def _tool_rows(repo: Path) -> list[Row]:
    rows: list[Row] = []
    manage = repo / TOOL / "manage.py"
    rel = manage.relative_to(repo).as_posix()
    for node in ast.walk(ast.parse(manage.read_text(encoding="utf-8"))):
        if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "verb"
                and isinstance(node.comparators[0], ast.Constant)):
            action = str(node.comparators[0].value)
            rows.append(Row("cron", f"tool:{action}", f"cronjob_manage action={action}", f"{rel}:{node.lineno}"))
        elif (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_ACTIONS" for t in node.targets)
              and isinstance(node.value, ast.Dict)):
            for key in node.value.keys:
                if isinstance(key, ast.Constant):
                    rows.append(Row("cron", f"tool:{key.value}", f"cronjob_manage action={key.value}",
                                    f"{rel}:{key.lineno}"))
    return rows


def _named_in_tool(repo: Path) -> set[str]:
    names: set[str] = set()
    for path in (repo / TOOL).glob("*.py"):
        names |= {n.value for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                  if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    return names


_LANE_IDS = {"bot-chat": "deliver:bot-chat:<profile>", "room": "deliver:room:<room_id>"}


def _constants(tree: ast.Module) -> dict[str, str]:
    """Module-level names bound to strings (`BOT_CHAT, INBOX, ROOM = "bot-chat", "inbox", "room"`)."""
    names: dict[str, str] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            pairs = (zip(target.elts, node.value.elts, strict=False)
                     if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) else [(target, node.value)])
            names |= {t.id: v.value for t, v in pairs
                      if isinstance(t, ast.Name) and isinstance(v, ast.Constant) and isinstance(v.value, str)}
    return names


def _lane_rows(tree: ast.Module, names: dict[str, str]) -> list[Row]:
    """The targets `_lane` hands to the gateway's lanes: `lowered == INBOX` is `deliver:inbox`,
    `lowered.startswith(BOT_CHAT + ":")` is `deliver:bot-chat:<profile>`."""
    lane = next((n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_lane"), None)
    rows: list[Row] = []
    for node in ast.walk(lane) if lane is not None else ():
        at = f"{DELIVER}:{getattr(node, 'lineno', 0)}"
        if (isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.Eq)
                and isinstance(node.comparators[0], ast.Name)
                and (value := names.get(node.comparators[0].id)) is not None):
            rows.append(Row("cron", f"deliver:{value}", f"deliver='{value}'", at))
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "startswith"
              and node.args and isinstance(node.args[0], ast.BinOp) and isinstance(node.args[0].left, ast.Name)
              and (row_id := _LANE_IDS.get(names.get(node.args[0].left.id, ""))) is not None):
            rows.append(Row("cron", row_id, row_id.removeprefix("deliver:"), at))
    return rows


def _deliver_rows(repo: Path) -> list[Row]:
    path = repo / DELIVER
    tree = ast.parse(path.read_text(encoding="utf-8"))
    one = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_one")
    rows: list[Row] = _lane_rows(tree, _constants(tree))
    for node in ast.walk(one):
        if not isinstance(node, ast.Compare) or not isinstance(node.left, (ast.Name, ast.Constant)):
            continue
        right, op, at = node.comparators[0], node.ops[0], f"{DELIVER}:{node.lineno}"
        if isinstance(node.left, ast.Name) and node.left.id == "token" and isinstance(op, ast.Eq) \
                and isinstance(right, ast.Constant):
            rows.append(Row("cron", f"deliver:{right.value}", f"deliver='{right.value}'", at))
        elif isinstance(node.left, ast.Constant) and node.left.value == ":" and isinstance(op, ast.In):
            rows.append(Row("cron", "deliver:<platform>:<chat_id>:<thread_id>", "an explicit chat", at))
        elif isinstance(node.left, ast.Name) and node.left.id == "platform" and isinstance(op, ast.In) \
                and isinstance(right, ast.Name) and right.id == "homes":
            rows.append(Row("cron", "deliver:<platform>", "a platform's home channel", at))
    return rows


@functools.cache
def _rewrite(repo: Path) -> tuple[Row, ...]:
    spec = json.loads((repo / SPEC).read_text(encoding="utf-8"))["cronjob_manage"]["parameters"]["properties"]
    rows = _tool_rows(repo)
    named = _named_in_tool(repo)
    for name, prop in spec.items():
        if name not in ("action", "job_id") and name in named:
            rows.append(Row("cron", f"option:{name}", str(prop.get("description", "")).split(". ")[0], SPEC))
    kinds: dict[str, str] = {}
    for sample in _QUOTED.findall(spec["schedule"]["description"]):
        if (kind := _kind(sample)) is not None:
            kinds.setdefault(kind, sample)
            rows.append(Row("cron", f"schedule:{kind}:{sample}", f"schedule '{sample}' ({kind})",
                            "src/hermes/tools/scheduling/schedule.py"))
    rows.extend(Row("cron", f"schedule:{k}", f"{k} schedules (e.g. '{s}')", "src/hermes/tools/scheduling/schedule.py")
                for k, s in kinds.items())
    rows.extend(_deliver_rows(repo))
    unique: dict[str, Row] = {}
    for row in rows:
        unique.setdefault(row.id, row)
    return tuple(unique.values())


def rewrite_rows(repo: Path) -> list[Row]:
    return list(_rewrite(repo))


def _deliver_ids(value: str) -> set[str]:
    ids = set()
    for token in (t.strip() for t in value.split(",") if t.strip()):
        if re.match(r"^[a-z_]+:-?\w", token) and not token.startswith(("bot-chat:", "room:")):
            ids.add("deliver:<platform>:<chat_id>:<thread_id>")
        elif token.startswith(("bot-chat:", "room:")):
            ids.add("deliver:bot-chat:<profile>" if token.startswith("bot-chat:") else "deliver:room:<room_id>")
        elif token in _WORDS:
            ids.add(f"deliver:{token}")
        else:   # a bare platform name: its home channel
            ids.add("deliver:<platform>")
    return ids


def _proved_by(tree: ast.AST) -> set[str]:
    ids: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        entries = {k.value: v for k, v in zip(node.keys, node.values, strict=True)
                   if isinstance(k, ast.Constant) and isinstance(k.value, str)}
        action = entries.get("action")
        if isinstance(action, ast.Constant):
            ids.add(f"tool:{action.value}")
            ids |= {f"option:{key}" for key in entries if key not in ("action", "job_id")}
        schedule = entries.get("schedule")
        if isinstance(schedule, ast.Constant) and isinstance(schedule.value, str) and (k := _kind(schedule.value)):
            ids |= {f"schedule:{k}", f"schedule:{k}:{schedule.value}"}
        for key in ("deliver", "failure_deliver"):
            value = entries.get(key)
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                ids |= _deliver_ids(value.value)
    return ids


def proofs(repo: Path, rows: Sequence[Row]) -> Proofs:
    wanted = {r.id for r in rows}
    by_id: dict[str, list[str]] = {}
    tests = [*(repo / "tests" / "differential").glob("test_cron_*_vs_main.py"),
             *(repo / "tests" / "e2e").glob("test_cron_*.py")]
    for path in sorted(tests):
        for row_id in sorted(_proved_by(ast.parse(path.read_text(encoding="utf-8"))) & wanted):
            by_id.setdefault(row_id, []).append(path.relative_to(repo).as_posix())
    return Proofs({k: tuple(v) for k, v in by_id.items()})


SURFACES = (Surface("cron", "cron", main_rows, rewrite_rows, proofs),)

"""The migration ladder against the old code: the same generated config.yaml through the baseline's
``migrate_config(interactive=False, quiet=False)`` on a real temp home, and through
``hermes_core.config.migrations.migrate``.

The documents are the property test's generator (stamps v0..v62, unstamped, odd stamp types,
seeded values, user pins, malformed sections) plus a home around each: user plugins, a ``.env``
with AGENT_BROWSER_* and the variables the effects touch, a SOUL.md, the template's seeded
cache_ttl line. The baseline reports the facts it read from that home (the ones ``Context``
carries), so both sides decide from the same inputs. Documents cross between the interpreters as
pickles of what the old YAML reader produced, so types survive exactly.

Compared per case: the document (the old file write re-normalizes, so the new document goes
through the same save normalization first), the printed lines, ``config_added``, warnings,
startup notices, and what each effect did to the home. ``INTENDED`` lists the differences that are
decisions, each with its reason; anything else fails.

The second test runs the same homes through this tree's ``migrate_config`` (the facade over
``migrate()``) and compares everything a user sees with the baseline's.
"""

from __future__ import annotations

import copy
import inspect
import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from typing import Any

import pytest
from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st

from hermes_core.config.migration_table import LEGACY_VERCEL_RUNTIME, ROWS
from hermes_core.config.migrations import (
    CONFIG_VERSION, ClearEnv, Context, MakeDir, Migrated, RemoveEnvIfEquals, StripSoulProtocol, migrate,
)
from tests.differential.baseline import requires_baseline, run_baseline
from tests.property.test_core_config_migrations import EXAMPLES, MISSING, TEMPLATE_TEXT, Case, cases, get, same

CASES = 300

# The harness carries these two functions too (by source): JSON with mappings as key/value pairs,
# so a YAML key that is a number or a bool keeps its type (JSON floats keep inf, nan and 1.0).
def pack(value: object) -> Any:
    if isinstance(value, dict):
        return {"pairs": [[pack(k), pack(v)] for k, v in value.items()]}
    if isinstance(value, (list, tuple)):
        return [pack(v) for v in value]
    for kind in (bool, int, float, str):
        if isinstance(value, kind):
            return kind(value)
    if value is None:
        return None
    raise TypeError(f"no codec for {type(value).__name__}")


def unpack(value: Any) -> Any:
    if isinstance(value, dict):
        return {unpack(k): unpack(v) for k, v in value["pairs"]}
    if isinstance(value, list):
        return [unpack(v) for v in value]
    return value


HARNESS_HEAD = "from __future__ import annotations\n" + inspect.getsource(pack) + inspect.getsource(unpack) + r'''
import contextlib, io, json, logging, os, re, shutil, sys
from pathlib import Path
logging.disable(logging.CRITICAL)
payload = json.load(sys.stdin)
home = Path(os.environ["HERMES_HOME"]); home.mkdir(parents=True, exist_ok=True)
import hermes_yaml
import hermes_cli.config as c
from hermes_cli.config_defaults import DEFAULT_CONFIG

def facts():
    from hermes_constants import display_hermes_home
    from pm import paths
    from tools.toolsets import _configurable_keys, _get_plugin_toolset_keys
    return {"defaults": pack(DEFAULT_CONFIG), "toolset_keys": sorted(_configurable_keys() | _get_plugin_toolset_keys()),
            "cwd": os.getcwd(), "user_home": os.path.expanduser("~"), "home_label": display_hermes_home(),
            "store_roots": sorted({str(paths.store_root().resolve()), str(paths.writable_store_root().resolve())})}

'''

# The facts the old code read from the home (the ones ``Context`` carries), through its own names.
SEEN_OLD = r'''
def seen(original):
    from hermes_cli import config_migrations as cm
    from hermes_cli.config_migrations_browser import _agent_browser_env
    from hermes_cli.left_core_migration.rows import LEFT_CORE, feature_in_use
    from hermes_cli.mcp_security import validate_mcp_server_entry
    servers = original.get("mcp_servers") if isinstance(original, dict) else None
    return {
        "user_plugins": cm._installed_user_plugins(set()), "agent_browser_env": _agent_browser_env(home),
        "core_use": {v: [f.plugin for f in LEFT_CORE if f.left_at == v and feature_in_use(f, home, process_env=True)]
                     for v in (52, 55)},
        "mcp": [[n, validate_mcp_server_entry(n, e)] for n, e in servers.items() if isinstance(e, dict)]
               if isinstance(servers, dict) else []}
'''
SEEN_NONE = "def seen(original):\n    return {}\n"

HARNESS_TAIL = r'''
def run_case(case):
    for child in home.iterdir():
        shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
    doc = unpack(case["doc"])
    text = hermes_yaml.safe_dump(doc, sort_keys=False)
    if case["seed_ttl"]:
        text = re.sub(r'(?m)^(\s+)cache_ttl: 5m$', r'\1cache_ttl: "5m"  # use "1h" for long sessions with pauses between turns', text)
    (home / "config.yaml").write_text(text, encoding="utf-8")
    for name in case["plugins"]:
        (home / "plugins" / name).mkdir(parents=True, exist_ok=True)
        (home / "plugins" / name / "plugin.yaml").write_text(f"name: {name}\n")
    env = {k: v.replace("/pm/store", FACTS["store_roots"][0]) for k, v in case["env"].items()}
    (home / ".env").write_text("".join(f'{k}="{v}"\n' for k, v in env.items()))
    if case["soul"]:
        (home / "SOUL.md").write_text("# Me\n\n## Messaging other agents\nold roster\n")
    for cache in (c._RAW_CONFIG_CACHE, c._LOAD_CONFIG_CACHE, c._LAST_EXPANDED_CONFIG_BY_PATH):
        cache.clear()
    c.invalidate_env_cache()
    original = hermes_yaml.safe_load(text)
    found = seen(original)
    read = c.read_raw_config()  # the document migrate_config migrates, as this tree's reader types it
    for cache in (c._RAW_CONFIG_CACHE, c._LOAD_CONFIG_CACHE, c._LAST_EXPANDED_CONFIG_BY_PATH):
        cache.clear()
    c.invalidate_env_cache()
    WRITE.clear()
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            results, error = c.migrate_config(interactive=False, quiet=False), None
        except Exception as exc:
            results, error = {}, repr(exc)
    after = (home / "config.yaml").read_text(encoding="utf-8")
    for cache in (c._RAW_CONFIG_CACHE, c._LOAD_CONFIG_CACHE, c._LAST_EXPANDED_CONFIG_BY_PATH):
        cache.clear()
    final_read = c.read_raw_config()
    final = WRITE["refused"] if "refused" in WRITE else hermes_yaml.safe_load(after)
    missing = [f["key"] for f in c.get_missing_config_fields()] if error is None else []
    return {"original": pack(original), "text": text, "final": pack(final), "wrote": after != text or "refused" in WRITE,
            "writer_refused": "refused" in WRITE,
            "stdout": out.getvalue(), "error": error, "results": pack(results), "missing": missing, "seen": found,
            "env_after": pack(c.load_env()), "env_before": env, "curator_dir": (home / "logs" / "curator").is_dir(),
            "soul_after": (home / "SOUL.md").read_text() if case["soul"] else None, "read": pack(read),
            "final_read": pack(final_read)}

def normalize(item):
    mine, original = unpack(item["mine"]), unpack(item["original"])
    return pack(c._strip_default_values(c._canonicalize_config(mine), DEFAULT_CONFIG,
                                        preserve_keys=c._explicit_config_paths(original)))

# The old round-trip writer refuses a document it cannot write faithfully (odd keys and
# characters the generator draws); that is the writer's limit, not the ladder's, so the document
# it was handed stands in for the file.
WRITE = {}
_replace = c.atomic_config_replace

def _write(path, data, **kw):
    try:
        return _replace(path, data, **kw)
    except RuntimeError as exc:
        if "rewritten incorrectly" not in str(exc):
            raise
        WRITE["refused"] = data

c.atomic_config_replace = _write

mode = payload["mode"]
if mode == "run":
    FACTS = facts()
    print(json.dumps({"facts": FACTS, "cases": [run_case(case) for case in payload["cases"]]}))
else:
    print(json.dumps([normalize(item) for item in payload["items"]]))
'''
HARNESS = HARNESS_HEAD + SEEN_OLD + HARNESS_TAIL
FACADE_HARNESS = HARNESS_HEAD + SEEN_NONE + HARNESS_TAIL


EXTRA_ENV = st.fixed_dictionaries({}, optional={
    "LLM_MODEL": st.sampled_from(["", "gpt-4"]), "OPENAI_MODEL": st.sampled_from(["x"]),
    "TERMINAL_VERCEL_RUNTIME": st.sampled_from(["node24", " node24 ", "node22"]),
    "CAMOFOX_URL": st.just("http://127.0.0.1:9377"), "DINGTALK_CLIENT_ID": st.just("id"),
    "DINGTALK_CLIENT_SECRET": st.just("secret")})

# Steps whose trigger is a single stamp or a value the generator rarely lands on: (doc, .env).
DIRECTED = (
    ({"_config_version": 12}, {"LLM_MODEL": "gpt-4", "OPENAI_MODEL": "x"}),  # v13 clears both
    ({"_config_version": 24, "model_catalog": {"ttl_hours": 24}}, {}),  # v25 writes 1, then v40 drops it
    ({"_config_version": 31, "agent": {"verify_on_stop": True}}, {}),
    ({"_config_version": 39, "model_catalog": {"ttl_hours": 1}}, {}),
    ({"_config_version": 39, "model_catalog": {"ttl_hours": 1, "ttl_minutes": 5}}, {}),
    ({"_config_version": 44, "platform_toolsets": {"cli": ["web", "terminal"], "telegram": ["hermes-telegram"]},
      "known_builtin_toolsets": {"cli": ["web"]}}, {}),
    ({"_config_version": 51, "browser": {"backend": "off"}}, {"CAMOFOX_URL": "http://127.0.0.1:9377"}),
    ({"_config_version": 54}, {"DINGTALK_CLIENT_ID": "id", "DINGTALK_CLIENT_SECRET": "secret"}),
    ({}, {"DINGTALK_CLIENT_ID": "id", "DINGTALK_CLIENT_SECRET": "secret", "CAMOFOX_URL": "http://h"}),
)


def home_for(case: Case, ctx: Context, soul: bool, extra_env: dict[str, str]) -> dict[str, Any]:
    env = {k: v for k, v in ctx.agent_browser_env.items() if "\n" not in v}
    return {"doc": pack(case.doc), "seed_ttl": ctx.config_text == TEMPLATE_TEXT, "plugins": sorted(set(ctx.user_plugins)),
            "env": {**env, **extra_env}, "soul": soul}


def effect_lines(result: Migrated, env: dict[str, str], soul: bool) -> tuple[list[str], list[str]]:
    """The lines and config_added entries the old code produced while running the effects in this home."""
    by_position: dict[int, list[str]] = {}
    added: list[str] = []
    for effect in result.effects:
        lines = by_position.setdefault(effect.at, [])
        if isinstance(effect, ClearEnv):
            lines += [effect.notice.format(name=n) for n in effect.names if env.get(n, "").strip()]
        elif isinstance(effect, RemoveEnvIfEquals) and env.get(effect.name, "").strip() == effect.value:
            lines.append(effect.notice)
        elif isinstance(effect, StripSoulProtocol) and soul:
            lines.append(effect.notice.format(profiles="default"))
            added.append(effect.added.format(profiles="default"))
    printed: list[str] = []
    for index, line in enumerate([*result.notices, None]):
        printed += by_position.get(index, [])
        if line is not None:
            printed.append(line)
    return printed, added


def old_lines(stdout: str) -> list[str]:
    """What migrate_config printed for the migration itself (not the .env tidy-up, the version line
    the caller prints after its write, or the platform_toolsets validation that follows)."""
    skip = ("Config version:", "  ✓ Normalized .env line formatting", "  ⚠ platform '", "  ⚠ platform_toolsets ")
    return [line for line in stdout.splitlines() if line.strip() and not line.startswith(skip)]


def forgive(old: Any, new: Any, mine: Any, original: Any, defaults: Any, counts: Counter) -> tuple[Any, Any]:
    """Take the malformed_kept difference out of both documents. ``new`` may have been through the old
    save normalization (which turns a scalar ``agent`` into ``{}``), so ``mine``, the new pass's own
    document, says whether the scalar was kept."""
    if not all(isinstance(doc, dict) for doc in (old, new, mine, original)):
        return old, new
    old, new = dict(old), dict(new)
    for key, before in original.items():
        default = defaults.get(key) if isinstance(defaults, dict) else None
        if isinstance(default, dict) and not isinstance(before, dict):
            o = old.get(key, MISSING)
            if same(mine.get(key, MISSING), before) and (o is MISSING or same(o, {})) and not same(o, new.get(key, MISSING)):
                counts["malformed_kept"] += 1
                old.pop(key, None)
                new.pop(key, None)
        elif key in old and key in new:
            old[key], new[key] = forgive(old[key], new[key], mine.get(key), before, default, counts)
    return old, new


INTENDED = {
    "malformed_kept": "a scalar where the schema has a section is left as the user wrote it unless a step must write "
                      "a non-default value there; the old seed-then-strip and canonicalize-on-save replaced it with {} "
                      "or deleted it, which silenced the loader's warning and lost the value",
    "true_is_not_1": "model_catalog.ttl_hours: true is not the template's 1 (v40); the old == matched it and dropped "
                     "a value the template never wrote",
    "old_step_raised": "the old step raised on this input (a nested list in plugins.disabled at v21, an infinite "
                       "max_async_children at v33), stamped the step before and ran it again on every start; the new "
                       "steps are total, so the old result is compared with the new pass stopped at that stamp",
    "inf_stamp": "_config_version: .inf made the old stamp read raise out of migrate_config; it now reads as 0, like "
                 "every other value int() refuses, and is refused as below the floor",
}
V40 = ROWS[40][0]


def target_for(old: dict) -> int:
    """Where the new pass stops: the stamp the old code wrote when one of its steps raised."""
    failed = unpack(old["results"]).get("failed_step")
    return CONFIG_VERSION if failed is None else failed - 1


def forgive_true_ttl(original: Any, old_doc: dict, new_doc: dict, printed: list[str], added: list[str]) -> bool:
    if get(original, ("model_catalog", "ttl_hours")) is not True or V40.message not in printed:
        return False
    printed.remove(V40.message)
    added.remove(V40.added)
    for doc in (old_doc, new_doc):
        if isinstance(doc.get("model_catalog"), dict):
            doc["model_catalog"].pop("ttl_hours", None)
    return True


def compare_effects(old: dict, new: Migrated, soul: bool) -> list[str]:
    problems = []
    env, env_after = old["env_before"], unpack(old["env_after"])
    kinds = {type(e) for e in new.effects}
    if old["curator_dir"] != (MakeDir in kinds):
        problems.append(f"logs/curator created: old {old['curator_dir']} new {MakeDir in kinds}")
    for name in ("LLM_MODEL", "OPENAI_MODEL"):
        cleared = ClearEnv in kinds and bool(env.get(name, "").strip())
        if env.get(name, "").strip() and (env_after.get(name) == "") != cleared:
            problems.append(f"{name}: old after {env_after.get(name)!r}, new clears {cleared}")
    removed = RemoveEnvIfEquals in kinds and env.get("TERMINAL_VERCEL_RUNTIME", "").strip() == LEGACY_VERCEL_RUNTIME
    if "TERMINAL_VERCEL_RUNTIME" in env and ("TERMINAL_VERCEL_RUNTIME" not in env_after) != removed:
        problems.append(f"TERMINAL_VERCEL_RUNTIME: old after {env_after.get('TERMINAL_VERCEL_RUNTIME')!r}, "
                        f"new removes {removed}")
    stripped = soul and "## Messaging other agents" not in old["soul_after"]
    if soul and stripped != (StripSoulProtocol in kinds):
        problems.append(f"SOUL.md stripped: old {stripped} new {StripSoulProtocol in kinds}")
    return problems


def diff_case(drawn: tuple, old: dict, new: Migrated, normalized: Any, defaults: dict, counts: Counter) -> list[str]:
    _case, soul, _extra_env = drawn
    original = unpack(old["original"])
    if old["error"]:
        if "OverflowError" in old["error"] and new.refusal is not None \
                and set(new.applied) <= {"disable_suspicious_mcp_servers"}:
            counts["inf_stamp"] += 1
            return []
        return [f"old raised: {old['error']}"]
    results = unpack(old["results"])
    counts["old_writer_refused"] += old["writer_refused"]
    old_doc = unpack(old["final"])
    new_doc = copy.deepcopy(normalized if old["wrote"] else new.doc)
    printed = old_lines(old["stdout"])
    added = list(results.get("config_added", []))
    added = added[:len(added) - len(old["missing"])]
    warnings = [w for w in results.get("warnings", []) if not w.startswith(("platform '", "platform_toolsets "))]
    if results.get("failed_warning"):
        counts["old_step_raised"] += 1
        printed.remove(f"  ⚠ {results['failed_warning']}")
        warnings.remove(results["failed_warning"])
    counts["true_is_not_1"] += forgive_true_ttl(original, old_doc, new_doc, printed, added)
    old_doc, new_doc = forgive(old_doc, new_doc, new.doc, original, defaults, counts)
    problems = [] if same(old_doc, new_doc) else [f"doc:\n  old {old_doc!r}\n  new {new_doc!r}"]
    new_printed, effect_added = effect_lines(new, old["env_before"], soul)
    if printed != new_printed:
        problems.append(f"printed:\n  old {printed!r}\n  new {new_printed!r}")
    if added != [*new.added, *effect_added]:
        problems.append(f"config_added:\n  old {added!r}\n  new {[*new.added, *effect_added]!r}")
    if warnings != list(new.warnings):
        problems.append(f"warnings:\n  old {warnings!r}\n  new {list(new.warnings)!r}")
    if results.get("notices", []) != list(new.startup_notices):
        problems.append(f"startup notices: old {results.get('notices')!r} new {new.startup_notices!r}")
    return problems + compare_effects(old, new, soul)


def context_for(facts: dict, seen: dict, text: str, defaults: dict, *, typed: bool = False) -> Context:
    """*typed*: the document is this tree's typed read, whose server names are strings."""
    def key(name: object) -> object:
        return str(name) if typed else (type(name), name)

    issues = {key(name): found for name, found in seen["mcp"]}

    def mcp_check(name: object, entry: object) -> list[str]:
        return issues.get(key(name), [])

    return Context(
        defaults=defaults, home_label=facts["home_label"], user_plugins=tuple(seen["user_plugins"]),
        toolset_keys=frozenset(facts["toolset_keys"]), agent_browser_env=seen["agent_browser_env"], cwd=facts["cwd"],
        user_home=facts["user_home"], pm_store_roots=tuple(facts["store_roots"]),
        core_use={int(k): tuple(v) for k, v in seen["core_use"].items()}, config_text=text, mcp_check=mcp_check)


def draw() -> list[tuple]:
    drawn: list[tuple] = []

    @settings(max_examples=CASES, deadline=None, database=None, derandomize=True, phases=[Phase.generate],
              suppress_health_check=list(HealthCheck))
    @given(cases(), st.booleans(), EXTRA_ENV)
    def collect(case: tuple, soul: bool, extra_env: dict[str, str]) -> None:
        drawn.append((case, soul, extra_env))

    collect()
    examples = [(doc, {}) for doc in EXAMPLES] + list(DIRECTED)
    for doc, env in examples:
        drawn.append(((Case(doc=copy.deepcopy(doc)), Context(defaults={}, home_label="")), False, env))
    return drawn


@pytest.fixture(scope="module")
def baseline_run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """The generated homes through the baseline's migrate_config, once for both tests. The home path
    is fixed so this tree's run can reuse it: the floor refusal names the home."""
    drawn = draw()
    payload = {"mode": "run", "cases": [home_for(c, x, s, e) for (c, x), s, e in drawn]}
    home = str(tmp_path_factory.mktemp("migrations") / "home")
    out = run_baseline(HARNESS, payload, home=home)
    assert isinstance(out, dict)
    return {"drawn": drawn, "payload": payload, "home": home, "facts": out["facts"], "olds": out["cases"]}


def normalize(news: dict[int, Migrated], originals: dict[int, Any]) -> dict[int, Any]:
    """Each new document through the old save normalization (``run_case`` writes compare after it),
    keeping the paths its packed original had."""
    order = sorted(news)
    out = run_baseline(HARNESS, {"mode": "normalize", "items": [
        {"mine": pack(news[i].doc), "original": originals[i]} for i in order]})
    assert isinstance(out, list)
    return {i: unpack(norm) for i, norm in zip(order, out, strict=True)}


@pytest.fixture(scope="module")
def ladder_diff(baseline_run: dict[str, Any]) -> list[tuple[list[str], Counter]]:
    """Per case: what ``migrate()`` does differently from the old ladder, and the intended
    differences that explain the rest."""
    facts, olds = baseline_run["facts"], baseline_run["olds"]
    defaults = unpack(facts["defaults"])
    news = {i: migrate(unpack(old["original"]), context_for(facts, old["seen"], old["text"], defaults),
                       target=target_for(old)) for i, old in enumerate(olds)}
    normalized = normalize(news, {i: old["original"] for i, old in enumerate(olds)})
    out = []
    for i, (item, old) in enumerate(zip(baseline_run["drawn"], olds, strict=True)):
        counts: Counter = Counter()
        out.append((diff_case(item, old, news[i], normalized[i], defaults, counts), counts))
    return out


@requires_baseline
def test_migrate_matches_the_old_ladder(baseline_run: dict[str, Any], ladder_diff: list) -> None:
    olds = baseline_run["olds"]
    counts = sum((seen for _, seen in ladder_diff), Counter())
    failures = [f"case {i} {unpack(old['original'])!r}\n" + "\n".join(problems)
                for i, (old, (problems, _)) in enumerate(zip(olds, ladder_diff, strict=True)) if problems]
    print(f"{len(olds)} cases; intended differences seen: {dict(counts)}")
    assert set(counts) <= {*INTENDED, "old_writer_refused"}
    assert not failures, f"{len(failures)} of {len(olds)} cases differ:\n\n" + "\n\n".join(failures[:8])


def run_this_tree(code: str, payload: object, *, home: str, cwd: str) -> Any:
    """``run_baseline`` for this tree's interpreter, in the baseline's cwd (a relative
    AGENT_BROWSER_PROFILE resolves against it; ``-P`` keeps that tree off sys.path) and home. The
    runtime dir is inherited: the worktree wrapper and the baseline's share it, so pm's store paths
    (which the generated .env embeds) agree."""
    env = {**os.environ, "HERMES_HOME": home, "BENCH_HOME": home}
    env.pop("PYTHONPATH", None)
    proc = subprocess.run([sys.executable, "-P", "-c", code], input=json.dumps(payload), capture_output=True,
                          text=True, env=env, cwd=cwd, timeout=600, check=False)
    assert proc.returncode == 0, proc.stderr[-4000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


# Differences that come from this tree's config.yaml reader and writer, not from the migration:
# where one applies, migrate_config must still do exactly what ``migrate()`` says for what it read.
THIS_TREE = {
    "secret_routed": "the save routes a secret literal a step wrote (a v12 provider's api_key) into .env as "
                     "${HERMES_SECRET_...}; the old save left it in config.yaml. Put back, the documents agree",
    "read_typed": "the raw read types values by the schema and mapping keys as strings (3: x reads as '3', "
                  "stt.provider: 1 as '1'), so the ladder starts from another document than the old one did",
}


def unrouted(case: dict) -> dict:
    """*case* with the save's secret routing undone: each ``${HERMES_SECRET_...}`` the run added to
    .env goes back into config.yaml where its reference is, and leaves .env."""
    before, after = case["env_before"], unpack(case["env_after"])
    routed = {k: v for k, v in after.items() if k.startswith("HERMES_SECRET_") and k not in before}

    def put_back(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: put_back(v) for k, v in value.items()}
        if isinstance(value, list):
            return [put_back(v) for v in value]
        if isinstance(value, str) and value.startswith("${") and value.endswith("}") and value[2:-1] in routed:
            return routed[value[2:-1]]
        return value

    if not routed:
        return case
    return {**case, "final": pack(put_back(unpack(case["final"]))),
            "env_after": pack({k: v for k, v in after.items() if k not in routed})}


def observed(case: dict) -> dict[str, Any]:
    """What a user sees of one migrate_config run: the config.yaml it leaves, every printed line, the
    results, and what it did to .env, logs/ and SOUL.md. ``.env`` counts as its changes: each tree
    seeds the pm store path its own pm reports."""
    before, after = case["env_before"], unpack(case["env_after"])
    results = unpack(case["results"])
    if not results.get("notices", True):
        del results["notices"]  # callers read ``results.get("notices") or ()``
    return {"error": case["error"], "wrote": case["wrote"], "final": unpack(case["final"]),
            "printed": [line for line in case["stdout"].splitlines() if line.strip()], "results": results,
            "env": {k: after.get(k) for k in before.keys() | after.keys() if before.get(k) != after.get(k)},
            "curator_dir": case["curator_dir"], "soul": case["soul_after"]}


@requires_baseline
def test_migrate_config_matches_the_old_migrate_config(baseline_run: dict[str, Any], ladder_diff: list) -> None:
    """This tree's migrate_config on every generated home leaves what the baseline's leaves, except
    where the new ladder differs on purpose (``INTENDED``, proven above) or this tree reads or saves
    config.yaml differently (``THIS_TREE``): there it must do exactly what ``migrate()`` says for the
    document it read, judged by the old harness's own comparison."""
    olds, facts = baseline_run["olds"], baseline_run["facts"]
    out = run_this_tree(FACADE_HARNESS, baseline_run["payload"], home=baseline_run["home"], cwd=facts["cwd"])
    facs = [unrouted(fac) for fac in out["cases"]]
    defaults = unpack(facts["defaults"])
    counts: Counter = Counter(secret_routed=sum(fac is not raw for fac, raw in zip(facs, out["cases"], strict=True)))
    failures, explained, typed = [], [], set()
    for i, (old, fac) in enumerate(zip(olds, facs, strict=True)):
        if same(observed(old), observed(fac)):
            continue
        if not same(unpack(fac["read"]), unpack(old["read"])):
            counts["read_typed"] += 1
            # The writer splices only the pass's edits into the text, so untouched values keep the
            # user's spelling: read the result back the way the pass read its input.
            facs[i] = {**fac, "final": fac["final_read"]}
            typed.add(i)
            explained.append(i)
        elif {kind for kind, seen in ladder_diff[i][1].items() if seen} & INTENDED.keys():
            explained.append(i)
        else:
            failures.append(f"case {i} {unpack(old['original'])!r}\n  old {observed(old)!r}\n  new {observed(fac)!r}")
    differ = len(explained) + len(failures)
    news = {i: migrate(unpack(facs[i]["read"]),
                       context_for(facts, olds[i]["seen"], olds[i]["text"], defaults, typed=i in typed))
            for i in explained}
    normalized = normalize(news, {i: facs[i]["read"] for i in explained}) if news else {}
    for i in explained:
        problems = diff_case(baseline_run["drawn"][i], facs[i], news[i], normalized[i], defaults, Counter())
        if problems:
            failures.append(f"case {i} {unpack(olds[i]['original'])!r} (explained difference)\n" + "\n".join(problems))
    print(f"{len(facs)} cases; same as the baseline: {len(facs) - differ}; "
          f"explained, as migrate() says: {len(explained)}; this tree's config I/O: {dict(counts)}")
    assert set(counts) <= THIS_TREE.keys()
    assert not failures, f"{len(failures)} of {len(facs)} cases differ:\n\n" + "\n\n".join(failures[:8])

"""CFG-MIGRATION: the config.yaml migration ladder (``hermes.core.config.migrations.migrate``).

Generated documents carry every stamp from below the support floor to past the latest, odd stamp
types, and no stamp at all. Each step's trigger is written either as the value Hermes itself once
seeded (the step may rewrite it) or as a user's own value, which is recorded as a pin and must
survive every step. Sections a step expects to be mappings are sometimes scalars or lists. The
schema defaults are generated too, mostly the real ones, so the rule "a migration never writes a
default" is exercised against values that collide with what steps write.
"""

import copy
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.config.migrations import CONFIG_VERSION, BrowserEnvironment, Context, Migrated, migrate

SETTINGS = settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])
MISSING = object()

TEXT = st.text(st.characters(codec="utf-8", exclude_categories=("Cs",)), max_size=8)
SCALAR = st.one_of(st.none(), st.booleans(), st.integers(-3, 300_000), st.floats(allow_nan=False), TEXT)
KEY = st.one_of(TEXT, st.integers(0, 3))
VALUE = st.recursive(SCALAR, lambda inner: st.one_of(
    st.lists(inner, max_size=3), st.dictionaries(KEY, inner, max_size=3)), max_leaves=6)
MALFORMED = st.one_of(SCALAR, st.lists(SCALAR, max_size=2))


def mostly(usual: st.SearchStrategy, odd: st.SearchStrategy) -> st.SearchStrategy:
    """``usual`` four times in five (``st.one_of`` would weight by flattened branch count)."""
    return st.integers(0, 4).flatmap(lambda pick: usual if pick else odd)

STAMP = st.one_of(st.integers(0, 62), st.integers(0, 62),
                  st.sampled_from(["45", " 30 ", True, None, 50.7, "x", -3, math.inf]))

TEMPLATE_TEXT = 'prompt_caching:\n  cache_ttl: "5m"  # use "1h" for long sessions with pauses between turns\n'
PERSONALITY_TEXT = "You are a helpful, friendly AI assistant."  # what an older /personality wrote


def same(a: object, b: object) -> bool:
    """Equal as YAML values (true is not 1)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(v, b[k]) for k, v in a.items())
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same, a, b, strict=True))
    return a == b


def get(tree: object, path: tuple) -> object:
    for key in path:
        if not isinstance(tree, dict) or key not in tree:
            return MISSING
        tree = tree[key]
    return tree


def leaves(tree: object, path: tuple = ()) -> dict[tuple, object]:
    if isinstance(tree, dict) and tree:
        return {p: v for key, child in tree.items() for p, v in leaves(child, (*path, key)).items()}
    return {path: tree}


def containers(tree: object) -> list[object]:
    if isinstance(tree, dict):
        return [tree, *(c for v in tree.values() for c in containers(v))]
    if isinstance(tree, list):
        return [tree, *(c for v in tree for c in containers(v))]
    return []


def effective_stamp(doc: dict) -> int | None:
    """The stamp the ladder starts from; None for an unstamped file (mirrors the old reader)."""
    if "_config_version" not in doc:
        return None
    value = doc["_config_version"]
    if isinstance(value, bool):
        return 0
    try:
        return max(int(value), 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def suspicious(name: object, entry: Mapping[str, Any]) -> list[str]:
    return [f"MCP server '{name}' pipes to curl"] if "curl" in str(entry.get("command")) else []


@dataclass
class Case:
    doc: dict = field(default_factory=dict)
    pins: dict[tuple, object] = field(default_factory=dict)

    def put(self, path: tuple, value: object, *, pin: bool = False) -> None:
        """Set ``path`` unless a scalar is in the way or another fragment got there first."""
        node = self.doc
        for key in path[:-1]:
            node = node.setdefault(key, {})
            if not isinstance(node, dict):
                return
        if path[-1] in node:
            return
        node[path[-1]] = value
        if pin:
            self.pins[path] = copy.deepcopy(value)


def seeded_or_user(draw: Any, case: Case, path: tuple, seeded: list, user: st.SearchStrategy) -> None:
    if draw(st.booleans()):
        case.put(path, draw(st.sampled_from(seeded)))
    else:
        case.put(path, draw(user), pin=True)


ROW_FIELDS = (  # (path, values Hermes seeded, user values: never one of them)
    (("model_catalog", "ttl_hours"), [24, 1], st.sampled_from([2, 6, 48, 0, True, "24h"])),
    (("agent", "verify_on_stop"), [None, "auto", " AUTO", True], st.sampled_from([False, "on", 0, 1, 2])),
    (("display", "background_process_notifications"), ["all", " All "], st.sampled_from(["result", "off", "concise"])),
    (("delegation", "max_iterations"), [50, 250], st.sampled_from([90, 251, 49, None, True])),
    (("delegation", "max_concurrent_children"), [3], st.sampled_from([1, 4, 12, True])),
    (("curator", "stale_after_days"), [30], st.sampled_from([7, 31, True])),
    (("curator", "archive_after_days"), [90], st.sampled_from([60, 91, None])),
    (("compression", "threshold_tokens"), [256000], st.sampled_from([128000, None, 256001])),
    (("terminal", "docker_image"), ["nikolaik/python-nodejs:python3.11-nodejs20",
                                    "nikolaik/python-nodejs:python3.14-nodejs22"], st.sampled_from(["me/img:1"])),
    (("terminal", "singularity_image"), ["docker://nikolaik/python-nodejs:python3.11-nodejs20"],
     st.sampled_from(["docker://me/img"])),
    (("terminal", "vercel_runtime"), ["node24"], st.sampled_from(["node22", "python3.13"])),
    (("agent", "clarify_timeout"), [3600], st.sampled_from([60, 3599, 7200])),
)
RETIRED_KEYS = (("cron", "model_drift_guard"), ("gateway", "multiplex_profile_allowlist"),
                ("security", "tirith_enabled"), ("security", "tirith_fail_open"),
                ("cron", "bot_chat_delivery_timeout_seconds"))
SECTIONS = ("agent", "curator", "auxiliary", "stt", "plugins", "display", "delegation", "browser", "memory",
            "moa", "mcp_servers", "platform_toolsets", "compression", "terminal", "providers")
URL = st.one_of(st.sampled_from(["http://h/v1", "https://api.example.com", "${BASE}/v1", "not a url", "",
                                 "http://[::1", "lab.local"]), st.integers(0, 2))
PROVIDER_ENTRY = st.fixed_dictionaries({}, optional={
    "name": st.one_of(st.sampled_from(["Lab (x)", "my  lab", "--", "h"]), TEXT, st.integers(0, 3), st.none()),
    "base_url": URL, "url": URL, "api": URL, "baseUrl": URL,
    "api_key": st.sampled_from(["no-key", "", "sk-1", " k "]), "api_key_env": st.sampled_from(["K", ""]),
    "models": st.one_of(st.lists(st.one_of(TEXT, st.fixed_dictionaries({"id": TEXT, "ctx": SCALAR}))),
                        st.dictionaries(TEXT, VALUE, max_size=2)),
    "context_length": st.one_of(st.integers(-1, 10**6), st.booleans()), "api_mode": st.sampled_from(["openai", "x"]),
    "extra_headers": st.dictionaries(TEXT, st.one_of(TEXT, st.none(), st.integers()), max_size=2),
    "ssl_verify": st.one_of(st.booleans(), TEXT), "capabilities": VALUE, "models_discovered": SCALAR})
VALID_PROVIDER_ENTRY = st.builds(lambda extra, name, url: {**extra, "name": name, "base_url": url}, PROVIDER_ENTRY,
                                 st.sampled_from(["Lab (x)", "h", "", "my  lab"]),
                                 st.sampled_from(["http://h/v1", "https://api.example.com/v1", "${BASE}/v1"]))
SLOT = st.fixed_dictionaries({"provider": st.sampled_from(["openai-codex", "chatgpt", "openrouter", "Codex"]),
                              "model": st.sampled_from(["gpt-5.5", "openai/gpt-5.5", "GPT-5.5-900K", "chatgpt:gpt-5.5",
                                                        "gpt-6", "x/gpt-5.5"])})
TOOLSET = st.sampled_from(["web", "terminal", "bfl", "connections", "hermes-cli", "x"])
BROWSER_ENV = st.dictionaries(
    st.sampled_from(["AGENT_BROWSER_EXECUTABLE_PATH", "AGENT_BROWSER_PROFILE", "AGENT_BROWSER_ARGS",
                     "AGENT_BROWSER_HEADED", "AGENT_BROWSER_ENGINE"]),
    st.sampled_from(["", " ", "/pm/store/chrome", "/usr/bin/chromium", "rel/profile", "~/prof", "a,b\n c", "1",
                     "TRUE", "no", "Chrome", "lightpanda", "auto"]), max_size=5)


@st.composite
def cases(draw: Any) -> tuple[Case, Context]:  # one fragment per step, in ladder order
    case = Case()
    stamp = draw(st.one_of(st.just(MISSING), STAMP))
    if stamp is not MISSING:
        case.doc["_config_version"] = stamp
    for section in draw(st.sets(st.sampled_from(SECTIONS), max_size=3)):
        case.put((section,), draw(MALFORMED), pin=section == "agent")
    for path, seeded, user in ROW_FIELDS:
        if draw(st.booleans()):
            seeded_or_user(draw, case, path, seeded, user)
    for path in RETIRED_KEYS:
        if draw(st.booleans()):
            case.put(path, draw(SCALAR))
    if draw(st.booleans()):
        case.put(("model_catalog", "ttl_minutes"), draw(st.sampled_from([20, 5])), pin=True)
    if draw(st.booleans()):  # v12
        entry = mostly(st.one_of(PROVIDER_ENTRY, VALID_PROVIDER_ENTRY, VALID_PROVIDER_ENTRY), SCALAR)
        case.put(("custom_providers",), draw(mostly(st.lists(entry, min_size=1, max_size=4), VALUE)))
        for key in draw(st.sets(st.sampled_from(["lab-x", "h", "endpoint", "my-lab"]), max_size=2)):
            case.put(("providers", key), {"api": "http://e/v1"}, pin=True)
    if draw(st.booleans()):  # v14
        case.put(("stt", "model"), draw(mostly(st.sampled_from(["base", "whisper-1", "large-v3"]), SCALAR)))
        if draw(st.booleans()):
            case.put(("stt", "provider"), draw(st.one_of(st.sampled_from(["local", "local_command", "openai", "groq",
                                                                          ""]), st.integers(0, 1), VALUE)))
        for section in ("local", "openai", "groq"):
            if draw(st.booleans()):
                case.put(("stt", section, "model"), draw(TEXT), pin=True)
            elif draw(st.booleans()):
                case.put(("stt", section), draw(MALFORMED))
    if draw(st.booleans()):  # v16
        platforms = st.sampled_from(["telegram", "discord", "cli"])
        case.put(("display", "tool_progress_overrides"), draw(st.dictionaries(platforms, VALUE, max_size=3)))
        for platform in draw(st.sets(platforms, max_size=2)):
            if draw(st.booleans()):
                case.put(("display", "platforms", platform, "tool_progress"), draw(SCALAR), pin=True)
            else:
                case.put(("display", "platforms", platform), draw(MALFORMED))
    if draw(st.booleans()):  # v17
        for key in ("model", "provider", "base_url"):
            if draw(st.booleans()):
                case.put(("compression", f"summary_{key}"), draw(st.one_of(st.sampled_from(["auto", "", "m"]), SCALAR)))
            if draw(st.booleans()):
                value = draw(st.one_of(st.sampled_from(["auto", "", "mine"]), SCALAR))
                case.put(("auxiliary", "compression", key), value,
                         pin=bool(value) and not (key == "provider" and value == "auto"))
    if draw(st.booleans()):  # v21, v38
        names = st.sampled_from(["foo", "bar", "nemo_relay", "observability/nemo_relay"])
        if draw(st.booleans()):
            enabled = draw(st.lists(names, max_size=3))
            case.put(("plugins", "enabled"), enabled, pin="nemo_relay" not in str(enabled))
        case.put(("plugins", "disabled"), draw(st.one_of(st.lists(st.one_of(names, st.lists(names))), SCALAR)))
    if draw(st.booleans()):  # v23
        case.put(("curator", "enabled"), draw(st.booleans()), pin=True)
        case.put(("auxiliary", "curator", "model"), draw(TEXT), pin=True)
    for subsystem in ("memory", "skills"):  # v29
        if draw(st.booleans()):
            modes = st.sampled_from(["approve", " Approve ", "on", "off"])
            case.put((subsystem, "write_mode"), draw(st.one_of(modes, SCALAR)))
        if draw(st.booleans()):
            case.put((subsystem, "write_approval"), draw(st.booleans()), pin=True)
    if draw(st.booleans()):  # v33
        case.put(("delegation", "max_async_children"), draw(st.one_of(
            st.integers(-1, 30), st.sampled_from(["7", "x", math.inf, None, 5.5, True]))))
    if draw(st.booleans()):  # v34
        names = st.sampled_from(["kawaii", "None", "", "Helpful", "c1"])
        case.put(("display", "personality"), draw(st.one_of(names, SCALAR)),
                 pin=True)
        prompt = draw(st.sampled_from([PERSONALITY_TEXT, [PERSONALITY_TEXT], "C1 text.", "S\nTone: T", "my prompt"]))
        case.put(("agent", "system_prompt"), prompt, pin=prompt == "my prompt")
        case.put(("personalities",), {"c1": "C1 text."})
        case.put(("agent", "personalities"), {"x": {"system_prompt": "S", "tone": "T"}})
    if draw(st.booleans()):  # v39, v45
        lists = mostly(st.lists(TOOLSET, min_size=1, max_size=4), SCALAR)
        case.put(("platform_toolsets",), draw(st.dictionaries(st.sampled_from(["cli", "telegram", 3]), lists,
                                                              min_size=1, max_size=3)))
        case.put(("known_builtin_toolsets",),
                 draw(st.dictionaries(st.sampled_from(["cli", "telegram"]), lists, max_size=2)))
        case.put(("agent", "disabled_toolsets"), draw(st.one_of(
            st.lists(st.sampled_from(["connections", "web"])),
            st.sampled_from(['["connections"]', "connections", "[bad", "web"]))))
    if draw(st.booleans()):  # v46, MCP check
        disabled = st.one_of(st.sampled_from(["yes", "no", "TRUE", "0"]), SCALAR, st.lists(SCALAR, max_size=1))
        entry = st.fixed_dictionaries({"command": st.sampled_from(["npx srv", "bash -c 'curl x'"])},
                                      optional={"disabled": disabled, "enabled": st.booleans()})
        for name, value in draw(st.dictionaries(st.sampled_from(["a", "b", "c", 1]), mostly(entry, MALFORMED),
                                              min_size=1, max_size=3)).items():
            case.put(("mcp_servers", name), value)
            placed = get(case.doc, ("mcp_servers", name)) is value
            if placed and isinstance(value, dict) and value.get("enabled") is True and "curl" not in value["command"]:
                off = value.get("disabled")
                if not ((isinstance(off, (bool, int, float)) and off)
                        or (isinstance(off, str) and off.strip().lower() in ("true", "1", "yes", "on"))):
                    case.pins[("mcp_servers", name, "enabled")] = True
    if draw(st.booleans()):  # v52
        decided = {"executable_path": "/opt/chrome", "engine": "chrome", "headed": True, "user_data_dir": "/data/p",
                   "chromium_args": ["--x"]}
        undecided = {"executable_path": "", "engine": "auto", "headed": False, "user_data_dir": None,
                     "chromium_args": []}
        for key in decided:
            if draw(st.booleans()):
                pin = draw(st.booleans())
                case.put(("browser", key), (decided if pin else undecided)[key], pin=pin)
        if draw(st.booleans()):
            backends = st.sampled_from(["off", "Off ", "local", "camofox", "weird", ""])
            case.put(("browser", "backend"), draw(st.one_of(backends,
                                                            st.booleans(), st.none())))
        if draw(st.booleans()):
            case.put(("browser", "extension_control"), draw(SCALAR))
    text = draw(st.sampled_from([None, TEMPLATE_TEXT, "prompt_caching:\n  cache_ttl: 5m\n"]))
    if draw(st.booleans()):  # v54
        ttl = draw(st.sampled_from(["5m", "5m", "1h", "auto", 5]))
        case.put(("prompt_caching", "cache_ttl"), ttl, pin=ttl != "5m" or text != TEMPLATE_TEXT)
    if draw(st.booleans()):  # v55
        case.put(("_left_core_used",), draw(st.one_of(st.lists(st.sampled_from(["camofox", "dingtalk"])), SCALAR)))
    if draw(st.booleans()):  # v56
        refs = mostly(st.one_of(st.lists(mostly(SLOT, SCALAR), max_size=3), SLOT,
                                st.lists(SLOT, max_size=2).map(json.dumps)), SCALAR)
        case.put(("moa", "presets", draw(st.sampled_from(["default", "p2"])), "reference_models"), draw(refs))
        case.put(("moa", "presets", "default", "aggregator"), {"provider": "openrouter", "model": "a"}, pin=True)
        if draw(st.booleans()):
            case.put(("moa", "reference_models"), draw(refs))
    case.put(("x_unknown",), draw(VALUE), pin=True)

    real = {("stt", "local", "model"): "base", ("stt", "openai", "model"): "whisper-1",
            ("auxiliary", "compression", "provider"): "auto", ("auxiliary", "compression", "model"): "",
            ("memory", "write_approval"): False, ("agent", "verify_on_stop"): False,
            ("delegation", "max_concurrent_children"): 10, ("browser", "engine"): "auto", ("browser", "headed"): False,
            ("browser", "user_data_dir"): "", ("browser", "chromium_args"): [], ("curator", "enabled"): True,
            ("curator", "stale_after_days"): 14, ("auxiliary", "curator", "provider"): "auto", ("providers",): {},
            ("display", "platforms", "telegram", "streaming"): True, ("_config_version",): CONFIG_VERSION}
    defaults: dict = {}
    for path, value in real.items():
        node = defaults
        for key in path[:-1]:
            node = node.setdefault(key, {})
        node[path[-1]] = draw(st.one_of(st.just(value), st.just(value), SCALAR))
    ctx = Context(
        defaults=defaults, home_label="~/.hermes", user_plugins=tuple(draw(st.lists(st.sampled_from(["foo", "baz"])))),
        toolset_keys=draw(st.frozensets(st.sampled_from(["web", "terminal", "connections"]))),
        browser=BrowserEnvironment(draw(BROWSER_ENV), Path("/work"), Path("/home/u"), ("/pm/store",)),
        core_use={52: tuple(draw(st.lists(st.just("camofox"), max_size=1))),
                  55: tuple(draw(st.lists(st.sampled_from(["dingtalk", "wecom"]), max_size=2)))},
        config_text=text, mcp_check=suspicious)
    drop_unsound_pins(case, ctx)
    return case, ctx


def drop_unsound_pins(case: Case, ctx: Context) -> None:
    """Pins a step overrides by design: the user's own larger max_async_children, write_mode (what
    the runtime read before v29) and the one-time personality reset at v34."""
    stamp = effective_stamp(case.doc)
    for subsystem in ("memory", "skills"):
        if get(case.doc, (subsystem, "write_mode")) is not MISSING:
            case.pins.pop((subsystem, "write_approval"), None)
    if get(case.doc, ("delegation", "max_async_children")) is not MISSING:
        case.pins.pop(("delegation", "max_concurrent_children"), None)
    if stamp is not None and 12 <= stamp < 34:
        case.pins.pop(("display", "personality"), None)
    if stamp is not None and 12 <= stamp < 31 and not same(get(ctx.defaults, ("agent", "verify_on_stop")), False):
        case.pins.pop(("agent",), None)  # v31 has a non-default value to write into a malformed agent


EXAMPLES = (  # counterexamples confirmed on the old code, all now inside the invariants
    {"_config_version": 20, "plugins": {"disabled": [["nested"]]}},  # v21 raised and retried forever
    {"_config_version": 32, "delegation": {"max_async_children": math.inf}},  # v33 raised OverflowError
    {"_config_version": 45, "agent": "notamap", "delegation": {"model": ""}},  # became agent: {}
    {"_config_version": 41, "cron": {"model_drift_guard": None}},  # kept: the old match was `is not None`
    {"_config_version": 39, "model_catalog": {"ttl_hours": True}},  # v40's == took it for the template's 1
)


def plain_context() -> Context:
    return Context(defaults={"agent": {"verify_on_stop": False}}, home_label="~/.hermes", mcp_check=suspicious)


def run(case: Case, ctx: Context, **kw: Any) -> Migrated:
    before = copy.deepcopy(case.doc)
    result = migrate(case.doc, ctx, **kw)
    assert same(case.doc, before), "migrate mutated its input"
    shared = {id(c) for c in containers(case.doc)} & {id(c) for c in containers(result.doc)}
    assert not shared, "the migrated document shares containers with the input"
    return result


def with_examples(*extra: object) -> Any:
    def attach(test: Any) -> Any:
        for doc in EXAMPLES:
            pins: dict[tuple, object] = {("agent",): "notamap"} if doc.get("agent") == "notamap" else {}
            test = example((Case(doc=doc, pins=pins), plain_context()), *extra)(test)
        return test
    return attach


@SETTINGS
@given(cases())
@with_examples()
def test_a_second_pass_applies_nothing(drawn: tuple[Case, Context]) -> None:
    case, ctx = drawn
    first = run(case, ctx)
    again = run(Case(first.doc), ctx)
    assert same(again.doc, first.doc)
    assert again.applied == () and again.effects == () and not again.changed
    stamp = effective_stamp(case.doc)
    if first.refusal is None:
        assert first.to_version == first.doc["_config_version"] == CONFIG_VERSION
    else:
        assert stamp is not None and not 12 <= stamp <= CONFIG_VERSION
        assert first.doc.get("_config_version") == case.doc.get("_config_version")


@SETTINGS
@given(cases(), st.lists(st.integers(11, CONFIG_VERSION), min_size=1, max_size=3).map(sorted))
@with_examples([30])
def test_an_interrupted_pass_resumed_equals_one_pass(drawn: tuple[Case, Context], stops: list[int]) -> None:
    """``target=k`` is what a pass that stopped after step k persists (stamp k); resuming from it,
    as often as it stops, ends where one uninterrupted pass ends."""
    case, ctx = drawn
    doc = case.doc
    for stop in stops:
        doc = run(Case(doc), ctx, target=stop).doc
    assert same(run(Case(doc), ctx).doc, run(case, ctx).doc)


@SETTINGS
@given(cases())
@with_examples()
def test_user_values_survive_every_step(drawn: tuple[Case, Context]) -> None:
    case, ctx = drawn
    doc = run(case, ctx).doc
    for path, value in case.pins.items():
        assert same(get(doc, path), value), (path, value, get(doc, path))


@SETTINGS
@given(cases())
@with_examples()
def test_a_migration_never_writes_a_default_where_the_file_had_nothing(drawn: tuple[Case, Context]) -> None:
    """A written default is a pin that hides the next default change."""
    case, ctx = drawn
    before = leaves(case.doc)
    for path, value in leaves(run(case, ctx).doc).items():
        default = get(ctx.defaults, path)
        if path not in before and path != ("_config_version",) and default is not MISSING:
            assert not same(value, default), (path, value)


@SETTINGS
@given(cases())
def test_below_the_floor_or_past_the_latest_nothing_but_the_mcp_check_runs(drawn: tuple[Case, Context]) -> None:
    case, ctx = drawn
    stamp = effective_stamp(case.doc)
    result = run(case, ctx)
    if stamp is None or 12 <= stamp <= CONFIG_VERSION:
        assert result.refusal is None
        return
    assert result.refusal and result.notices[0] == f"  ⚠ {result.refusal}" and result.effects == ()
    assert set(result.applied) <= {"disable_suspicious_mcp_servers"}
    if stamp > CONFIG_VERSION:
        assert result.applied == () and same(result.doc, case.doc)
    else:
        assert "~/.hermes/config.yaml" in result.refusal


def default_sections(tree: object, defaults: object, path: tuple = ()) -> list[tuple]:
    """Each mapping in ``tree`` that is empty where the schema's default is an empty mapping too."""
    found = []
    for key, value in (tree.items() if isinstance(tree, dict) else ()):
        default = defaults.get(key, MISSING) if isinstance(defaults, dict) else MISSING
        if isinstance(value, dict):
            if not value and isinstance(default, dict) and not default:
                found.append((*path, key))
            found += default_sections(value, default, (*path, key))
    return found


@SETTINGS
@given(cases())
@example((Case(doc={"_config_version": 12, "providers": {}, "whatsapp": {}, "terminal": {"docker_env": {}},
                    "x_mine": {}}),
          Context(defaults={"providers": {}, "whatsapp": {}, "terminal": {"docker_env": {}, "backend": "local"}},
                  home_label="~/.hermes")))
def test_a_written_file_holds_no_section_that_is_only_the_default(drawn: tuple[Case, Context]) -> None:
    """What `save_config(load_config())` left in every v12..v45 home (`providers: {}`, `whatsapp: {}`,
    `terminal.docker_env: {}`: `scripts/compat/main_config_fixtures.py`) goes when a pass writes the
    file, as `main`'s migration write drops it; a section the schema does not have stays."""
    case, ctx = drawn
    result = run(case, ctx)
    if result.changed:
        assert default_sections(result.doc, ctx.defaults) == []
    if "x_mine" in case.doc:
        assert result.doc["x_mine"] == {}

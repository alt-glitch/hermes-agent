"""A plugin's delegation backend (`[[backend]] family = "delegation"`, API 1.6) at the plugin boundary, through a
real `Session` against a scripted provider: the schema it adds, per-task routes and refusals, failing closed, the
session's pin, profile routes, and `plugin.backends` selection and settings.

What each case holds is `main`'s contract (agent/subagents/routes.py, agent/delegation_registry.py,
agent/delegation_backends.py): the fixes it carries are named on each test.
"""

import json
import threading
from pathlib import Path

import pytest
from hermes_plugin import PluginError
from tests.integration.test_agent_delegation import ONE_SHOT, delegate, provider, tool_results

from hermes.agent import Session, render
from hermes.plugins import Plugins
from hermes.plugins.bindings.slash import run as run_command
from hermes.plugins.runtime.shared import shared

MANIFEST = """\
[plugin]
id = "routes"
name = "Routes"
version = "1.0.0"
api = "1.6"

[[backend]]
family = "delegation"
name = "pick"
label = "Pick routes"
summary = "The agent picks a route per subagent."
route_keys = ["daybreak"]
factory = "routes:pick"
check = "routes:check"

[[backend]]
family = "delegation"
name = "broken"
label = "Broken"
factory = "routes:pick"
check = "routes:never"

[[command]]
name = "mode"
description = "Switch the delegation backend"
handler = "routes:mode"
"""

CODE = """\
from hermes_plugin.delegation import DelegationBackend, Route, RouteRefused


class Pick(DelegationBackend):
    def task_parameters(self, config):
        names = [o["name"] for o in config.settings.get("options", [])]
        return {"option": {"type": "string", "enum": names, "description": "Which route."}} if names else {}

    def description(self, config):
        return "Each task may set `option`." if config.settings.get("options") else ""

    def route_task(self, task, config):
        chosen = task.params.get("option") or config.settings.get("default") or ""
        if chosen == "refuse":
            raise RouteRefused("the refuse route never runs")
        entry = next((o for o in config.settings.get("options", []) if o["name"] == chosen), None)
        if entry is None:
            return Route()
        return Route(model=entry.get("model", ""), profile=entry.get("profile", ""),
                     reasoning_effort=entry.get("reasoning_effort", ""),
                     service_tier=entry.get("service_tier", ""), label=chosen)


def pick(plugin):
    return Pick()


def check(plugin):
    return None


def never(plugin):
    return "it needs a thing this machine lacks"


def mode(call):
    name, _, flag = call.args.partition(" ")
    call.plugin.backends.select("delegation", name, now=call if flag == "--now" else None)
    return f"saved {name} ({call.surface})"
"""

OPTIONS = """\
delegation:
  backend: pick
  backends:
    pick:
      options:
        - {name: fast, model: fast-model}
        - {name: refuse}
        - {name: typo, model: x, reasoning_effort: hgih}
        - {name: tiered, model: x, service_tier: fast}
plugins:
  enabled: [routes]
"""


def install(home_path: Path) -> None:
    folder = home_path / "plugins" / "routes"
    folder.mkdir(parents=True)
    (folder / "plugin.toml").write_text(MANIFEST)
    (folder / "routes.py").write_text(CODE)


def models(log: Path, marker: str) -> list[str]:
    """The model of every request whose first user message starts with *marker*."""
    out = []
    for line in log.read_text().splitlines():
        body = json.loads(line)["body"]
        first = next((m["content"] for m in body.get("messages", []) if m["role"] == "user"), "")
        if str(first).startswith(marker):
            out.append(body["model"])
    return out


def delegate_tool(session: Session) -> dict:
    return next(t["function"] for t in session.surface.tools if t["function"]["name"] == "delegate_task")


def test_the_backends_parameters_join_the_schema_and_each_task_routes_alone(tmp_path: Path) -> None:
    """A routed task runs on its option's model and reports the route; a refused task is refused alone with
    `route.refused` while its sibling runs (`main`'s TaskRoute.error; 4b6c7f68d9 pins the schema)."""
    tasks = [{"goal": "FAST-GOAL: answer quickly", "option": "fast"},
             {"goal": "REFUSED-GOAL: never runs", "option": "refuse"}]
    queues = {"": [delegate(tasks=tasks), {"text": "Parent final."}], "FAST-GOAL": [{"text": "fast answer"}],
              "REFUSED-GOAL": [{"text": "a refused task ran"}]}
    with provider(tmp_path, queues, OPTIONS) as (home, environ, work, log):
        install(home.path)
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            schema = delegate_tool(session)
            session.run_turn("Delegate them.")
            (result,) = tool_results(session)
            pinned = json.loads(session.surface.to_json("v"))
    option = schema["parameters"]["properties"]["tasks"]["items"]["properties"]["option"]
    assert option["enum"] == ["fast", "refuse", "typo", "tiered"]
    assert schema["description"].endswith("\nEach task may set `option`.")
    assert pinned["delegation_backend"] == "pick"
    fast, refused = result["results"]
    assert fast["status"] == "completed" and fast["route"]["backend"] == "pick" and fast["route"]["label"] == "fast"
    assert fast["route"]["model"] == "fast-model"
    assert refused == {"task_index": 1, "status": "error", "summary": None, "api_calls": 0, "duration_seconds": 0,
                       "error": "Task 1: the refuse route never runs", "route": {"backend": "pick", "refused": True}}
    assert models(log, "FAST-GOAL") == ["fast-model"]
    assert models(log, "REFUSED-GOAL") == []


def test_an_unknown_effort_or_an_unoffered_speed_tier_refuses_the_task(tmp_path: Path) -> None:
    """`main`'s `_check_backend_effort` and `task_service_tier` (572ecbe43d): never the parent's level, never a
    tier the route does not serve."""
    tasks = [{"goal": "TYPO-GOAL: run", "option": "typo"}, {"goal": "TIER-GOAL: run", "option": "tiered"}]
    queues = {"": [delegate(tasks=tasks), {"text": "Parent final."}]}
    with provider(tmp_path, queues, OPTIONS) as (home, environ, work, _log):
        install(home.path)
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Delegate them.")
            (result,) = tool_results(session)
    assert result["error"] == (
        "Task 0: unknown reasoning_effort 'hgih' on this route. Use none or one of: minimal, low, medium, high, "
        "xhigh, max, ultra. Task 1: service_tier 'fast' is not available for model 'x' on provider 'the parent "
        "provider'. Omit service_tier or choose a model/provider that offers it.")


def test_a_missing_or_unavailable_backend_fails_closed_and_names_the_fix(tmp_path: Path) -> None:
    """`main`'s 9799efea71: never a run on another route."""
    queues = {"": [delegate(tasks=[{"goal": "NEVER-GOAL: run"}]), {"text": "Parent final."}],
              "NEVER-GOAL": [{"text": "a child ran"}]}
    for backend, words in (("missing", "Delegation backend 'missing' is not installed: no enabled plugin provides "
                                       "it. Install or enable the plugin that does (`hermes plugins list`), or "
                                       "switch back to the default backend (`hermes config set delegation.backend "
                                       "default`). No subagent was started."),
                           ("broken", "Delegation backend 'broken' is unavailable here (it needs a thing this "
                                      "machine lacks). Fix its setup, or switch back to the default backend: "
                                      "`/delegation default` for this session, or `hermes config set "
                                      "delegation.backend default`. No subagent was started.")):
        root = tmp_path / backend
        root.mkdir()
        config = f"delegation:\n  backend: {backend}\nplugins:\n  enabled: [routes]\n"
        with provider(root, {k: list(v) for k, v in queues.items()}, config) as (home, environ, work, log):
            install(home.path)
            with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
                session.run_turn("Delegate it.")
                (result,) = tool_results(session)
        assert result == {"error": words}
        assert models(log, "NEVER-GOAL") == []


def test_a_parameter_the_sessions_backend_does_not_take_is_refused(tmp_path: Path) -> None:
    """`main`'s 773691ae2f and 1c6cd5b8ec: a task carrying `option` under the default backend is refused and the
    refusal names the backend that declares it, instead of running on the default route."""
    tasks = [{"goal": "STRAY-GOAL: run", "option": "fast"}]
    queues = {"": [delegate(tasks=tasks), {"text": "Parent final."}], "STRAY-GOAL": [{"text": "ran"}]}
    config = OPTIONS.replace("  backend: pick\n", "")
    with provider(tmp_path, queues, config) as (home, environ, work, log):
        install(home.path)
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Delegate it.")
            (result,) = tool_results(session)
    assert result["error"] == (
        "Task 0: the delegation backend is 'default', which does not take 'option' (declared by 'pick'), so this "
        "task was not started. This session's delegate_task was built for another backend: run `/delegation "
        "default --now` to rebuild this session's delegate_task for 'default', or start a new session with /new.")
    assert models(log, "STRAY-GOAL") == []


def test_a_session_routes_on_the_backend_its_tools_were_built_from(tmp_path: Path) -> None:
    """`main`'s 4b6c7f68d9: a changed `delegation.backend` applies from the next session; a resumed session keeps
    the backend pinned with its tools; a new one takes the saved backend (06e36326f6)."""
    queues = {"": [delegate(tasks=[{"goal": "PINNED-GOAL: answer", "option": "fast"}]), {"text": "Parent final."},
                   {"text": "done"}],
              "PINNED-GOAL": [{"text": "fast answer"}]}
    with provider(tmp_path, queues, OPTIONS) as (home, environ, work, _log):
        install(home.path)
        with Session.open(home, environ=environ, cwd=work) as session:
            session.run_turn("hello")
        config = (home.path / "config.yaml").read_text().replace("  backend: pick\n", "  backend: default\n")
        (home.path / "config.yaml").write_text(config)
        with Session.resume(home, session.id, environ=environ, cwd=work) as again:
            assert again.surface.delegation_backend == "pick"
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as fresh:
            assert fresh.surface.delegation_backend == "default"
            assert "option" not in json.dumps(delegate_tool(fresh))


def test_a_profile_route_runs_the_child_as_that_profile(tmp_path: Path) -> None:
    """The child uses the profile's own model, not the parent's; an unknown profile refuses the task with the
    pointer to `hermes profile list` (`main`'s `_profile_home`)."""
    options = OPTIONS.replace("        - {name: fast, model: fast-model}\n",
                              "        - {name: coder, profile: coder}\n        - {name: ghost, profile: ghost}\n")
    tasks = [{"goal": "CODER-GOAL: answer", "option": "coder"}, {"goal": "GHOST-GOAL: answer", "option": "ghost"}]
    queues = {"": [delegate(tasks=tasks), {"text": "Parent final."}], "CODER-GOAL": [{"text": "coder answer"}]}
    with provider(tmp_path, queues, options) as (home, environ, work, log):
        install(home.path)
        coder = home.path / "profiles" / "coder"
        coder.mkdir(parents=True)
        parent = (home.path / "config.yaml").read_text().split("delegation:")[0]
        (coder / "config.yaml").write_text(parent.replace("default: fake-model", "default: coder-model"))
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Delegate them.")
            (result,) = tool_results(session)
    by_index = {entry["task_index"]: entry for entry in result["results"]}
    assert by_index[0]["status"] == "completed" and by_index[0]["route"]["model"] == "coder-model"
    assert by_index[1]["error"] == "Profile 'ghost' does not exist (see `hermes profile list`)."
    assert models(log, "CODER-GOAL") == ["coder-model"]


def test_plugin_backends_lists_selects_and_edits_its_own_block(tmp_path: Path) -> None:
    """`plugin.backends`: default first, every enabled plugin's backend with its availability; a selection is
    checked before it is written; a plugin edits only its own backends' blocks, comments kept."""
    with provider(tmp_path, {}, OPTIONS.replace("  backend: pick\n", "  backend: pick  # mine\n")) as (home, env,
                                                                                                   _w, _l):
        install(home.path)
        plugins = Plugins.open(home, env)
        backends = plugins.activation("routes").handle.backends
        listed = backends.list("delegation")
        assert [(b.name, b.available) for b in listed] == [("default", True), ("pick", True), ("broken", False)]
        assert listed[1].summary == "The agent picks a route per subagent." and listed[1].route_keys == ("daybreak",)
        assert listed[2].reason == "it needs a thing this machine lacks"
        with pytest.raises(PluginError, match="it needs a thing this machine lacks"):
            backends.select("delegation", "broken")
        backends.select("delegation", "default")
        assert backends.selected("delegation") == "default"
        backends.update_config("pick", lambda block: block.update(default="fast"))
        assert backends.config("pick")["default"] == "fast"
        with pytest.raises(PluginError, match="declares no backend 'model_map'"):
            backends.update_config("model_map", lambda block: None)
        text = (home.path / "config.yaml").read_text()
        plugins.close()
    assert "backend: default  # mine" in text and "default: fast" in text


def test_a_command_applying_a_backend_now_rebuilds_that_sessions_tools_at_its_next_turn(tmp_path: Path) -> None:
    """`main`'s apply_now (552f735368): saved, and that session's delegate_task is rebuilt for the new backend
    at its next turn; without `--now` the running session keeps its tools until /new."""
    config = OPTIONS.replace("  backend: pick\n", "")
    queues = {"": [{"text": "one"}, {"text": "two"}, {"text": "three"}]}
    with provider(tmp_path, queues, config) as (home, environ, work, _log):
        install(home.path)
        with Session.open(home, environ=environ, cwd=work) as session:
            session.run_turn("hello")
            assert session.surface.delegation_backend == "default"
            said = run_command(shared(home, environ, work), "mode", "pick", session_id=session.id, platform="cli")
            assert said == "saved pick (cli)"
            session.run_turn("again")
            assert session.surface.delegation_backend == "default"
            run_command(shared(home, environ, work), "mode", "pick --now", session_id=session.id, platform="cli")
            session.run_turn("and now")
            assert session.surface.delegation_backend == "pick"
            assert "option" in json.dumps(delegate_tool(session))
        with Session.resume(home, session.id, environ=environ, cwd=work) as again:
            assert again.surface.delegation_backend == "pick"


def test_after_a_rebuild_tasks_route_on_the_settings_as_saved_now(tmp_path: Path) -> None:
    """An option added after the session opened, then `--now`: the rebuilt schema offers it and the task runs on its
    model (main reads `delegation.*` live at each call), never refused against the settings the session opened
    with."""
    config = OPTIONS.replace("  backend: pick\n", "")
    queues = {"": [{"text": "one"}, delegate(tasks=[{"goal": "LATE-GOAL: answer", "option": "late"}]),
                   {"text": "done"}],
              "LATE-GOAL": [{"text": "late answer"}]}
    with provider(tmp_path, queues, config) as (home, environ, work, log):
        install(home.path)
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("hello")
            text = (home.path / "config.yaml").read_text().replace(
                "        - {name: fast, model: fast-model}\n",
                "        - {name: fast, model: fast-model}\n        - {name: late, model: late-model}\n")
            (home.path / "config.yaml").write_text(text)
            run_command(shared(home, environ, work), "mode", "pick --now", session_id=session.id, platform="cli")
            session.run_turn("Delegate it.")
            assert "late" in json.dumps(delegate_tool(session))
    assert models(log, "LATE-GOAL") == ["late-model"]


def test_a_refused_sibling_is_reported_with_the_background_result(tmp_path: Path) -> None:
    """The interactive path dispatches: the refused task's entry rides with the unit's delivered result."""
    tasks = [{"goal": "FAST-GOAL: answer quickly", "option": "fast"}, {"goal": "REFUSED-GOAL: no", "option": "refuse"}]
    queues = {"": [delegate(tasks=tasks), {"text": "Dispatched."}, {"text": "Got it."}],
              "FAST-GOAL": [{"text": "fast answer"}]}
    with provider(tmp_path, queues, OPTIONS) as (home, environ, work, log):
        install(home.path)
        ready = threading.Event()
        with Session.open(home, environ=environ, cwd=work) as session:
            session.on_completion(lambda _event: ready.set())
            session.run_turn("Delegate them.")
            (dispatched,) = tool_results(session)
            assert ready.wait(60), "the background unit never finished"
            frames = [render(notice) for notice in session.notices()]
    assert dispatched["status"] == "dispatched"
    assert len(frames) == 1 and "the refuse route never runs" in frames[0] and "fast answer" in frames[0]
    assert models(log, "REFUSED-GOAL") == []

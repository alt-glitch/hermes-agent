"""A plugin that raises, exits, hangs or imports a missing module is contained (bug class TS16).

Real plugin directories in a real profile, loaded through `Plugins`: the failing ones answer `Failed` with
the stage and reason a person needs, within the configured deadline, once; the good plugin beside them
answers as if they were not there; a stuck plugin is not called again.
"""

import time
from pathlib import Path

import pytest
from hermes_plugin import Ref

from hermes.core.home import Home
from hermes.plugins import Failed, Plugins, State

BODIES = {
    "good": "",
    "raises": "raise RuntimeError('boom at import')\n",
    "exits": "import sys\nsys.exit(0)\n",
    "hangs": "import time\ntime.sleep(3600)\n",
    "missing": "import not_a_real_module_xyz\n",
}


def make(root: Path, plugin_id: str, body: str, *, setup: str = "") -> None:
    where = root / plugin_id
    where.mkdir(parents=True)
    setup_line = 'setup = "code:setup"\n' if setup else ""
    (where / "plugin.toml").write_text(
        f'[plugin]\nid = "{plugin_id}"\nname = "{plugin_id}"\nversion = "1"\napi = 1\n{setup_line}\n'
        f'[[tool]]\nname = "{plugin_id.replace("-", "_")}_echo"\ndescription = "echo"\nhandler = "code:echo"\n'
        '[tool.parameters]\ntype = "object"\n')
    (where / "code.py").write_text(f"{body}def echo(*args):\n    return '{plugin_id} ok'\n\n"
                                   "def explode(*args):\n    raise ValueError('bad input')\n\n"
                                   f"def setup(plugin):\n    {setup or 'pass'}\n")


@pytest.fixture
def home(tmp_path: Path) -> Home:
    root = tmp_path / "home" / "plugins"
    for plugin_id, body in BODIES.items():
        make(root, plugin_id, body)
    make(root, "setup-raises", "", setup="raise KeyError('no token')")
    ids = [*BODIES, "setup-raises"]
    (tmp_path / "home" / "config.yaml").write_text(
        "plugins:\n  load_timeout_seconds: 1\n  enabled: [" + ", ".join(ids) + "]\n")
    return Home.at(tmp_path / "home")


def test_failing_plugins_are_contained_and_the_good_one_answers(home: Home) -> None:
    plugins = Plugins.open(home, {})
    expected = dict.fromkeys([*BODIES, "setup-raises"], State.ENABLED)
    expected |= {"disk-cleanup": State.NOT_ENABLED, "security-guidance": State.NOT_ENABLED}  # bundled, off
    assert {e.id: e.state for e in plugins.entries} == expected
    started = time.monotonic()
    answers = {pid: plugins.call(pid, Ref("code", "echo")) for pid in [*BODIES, "setup-raises"]}
    took = time.monotonic() - started
    assert answers["good"] == "good ok"
    reasons = {pid: a.reason for pid, a in answers.items() if isinstance(a, Failed)}
    assert reasons == {
        "raises": "import: code: RuntimeError: boom at import",
        "exits": "import: code: SystemExit(0) raised",
        "hangs": "import: code: timed out after 1 s",
        "missing": "import: code: ModuleNotFoundError: No module named 'not_a_real_module_xyz'",
        "setup-raises": "setup: KeyError: 'no token'",
    }
    assert took < 4, f"one hanging plugin held the others up ({took:.1f} s)"
    started = time.monotonic()
    again = plugins.call("hangs", Ref("code", "echo"))
    assert isinstance(again, Failed) and time.monotonic() - started < 0.5, "a failed plugin was loaded again"
    assert plugins.call("good", Ref("code", "echo")) == "good ok"
    plugins.close()


def test_a_handler_that_raises_fails_alone(home: Home) -> None:
    plugins = Plugins.open(home, {})
    failed = plugins.call("good", Ref("code", "explode"))
    assert isinstance(failed, Failed) and failed.reason == "ValueError: bad input"
    assert plugins.call("good", Ref("code", "echo")) == "good ok"
    missing = plugins.call("good", Ref("code", "no_such_function"))
    assert isinstance(missing, Failed) and "not a function" in missing.reason


def test_a_plugin_that_overruns_its_deadline_is_refused_after_three_stuck_calls(home: Home) -> None:
    root = home.path / "plugins"
    make(root, "slow", "")
    (root / "slow" / "code.py").write_text("import time\ndef wait(*a):\n    time.sleep(30)\n"
                                           "def echo(*a):\n    return 'slow ok'\n")
    (home.path / "config.yaml").write_text("plugins:\n  enabled: [slow]\n")
    plugins = Plugins.open(home, {})
    results = [plugins.call("slow", Ref("code", "wait"), deadline=0.2) for _ in range(3)]
    assert all(isinstance(r, Failed) and r.timed_out for r in results)
    refused = plugins.call("slow", Ref("code", "echo"), deadline=0.2)
    assert isinstance(refused, Failed) and "never returned" in refused.reason


@pytest.mark.parametrize("deadline", [None, 1.0])
def test_throwing_error_formatters_cannot_escape_the_plugin_boundary(deadline: float | None) -> None:
    from hermes.plugins.runtime.call import call

    class Unprintable(RuntimeError):
        def __str__(self) -> str:
            raise SystemExit("private message")

    def fail() -> None:
        raise Unprintable

    result = call(fail, deadline=deadline)
    assert isinstance(result, Failed) and isinstance(result.error, Unprintable)
    assert "private message" not in result.reason


def test_blocking_error_formatters_stay_inside_the_deadline() -> None:
    from threading import Event

    from hermes.plugins.runtime.call import Stuck, call

    release = Event()
    entered = Event()

    class Blocking(RuntimeError):
        def __str__(self) -> str:
            entered.set()
            release.wait(3)
            return "private message"

    def fail() -> None:
        raise Blocking

    stuck = Stuck()
    try:
        result = call(fail, deadline=0.25, stuck=stuck)
        assert entered.is_set()
        assert isinstance(result, Failed) and result.timed_out
        assert stuck.count() == 1
    finally:
        release.set()


def test_inline_interrupt_reaches_the_caller_even_during_error_reporting() -> None:
    from hermes.plugins.runtime.call import call

    class Interrupted(RuntimeError):
        def __str__(self) -> str:
            raise KeyboardInterrupt

    def interrupt(error: BaseException) -> None:
        raise error

    for error in (Interrupted(), KeyboardInterrupt()):
        with pytest.raises(KeyboardInterrupt):
            call(interrupt, error)
        assert isinstance(call(interrupt, error, deadline=1), Failed)


def test_close_failure_does_not_log_plugin_credentials(home: Home, caplog: pytest.LogCaptureFixture) -> None:
    plugins = Plugins.open(home, {})
    handle = plugins.activation("good").handle
    assert plugins.call("good", Ref("code", "echo")) == "good ok"
    completed = []

    def fail() -> None:
        raise ValueError("secret credential from shutdown")

    handle.on_close(lambda: completed.append(True))
    handle.on_close(fail)
    plugins.close()
    assert completed == [True]
    assert "a close callback failed" in caplog.text
    assert "secret credential" not in caplog.text

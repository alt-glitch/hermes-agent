"""API 1.6 terminal backends (`[[backend]] family = "terminal"`) through the real host and a real session.

A stand-in plugin `boxer` provides the backend `boxed`: its factory boxes every command line through
`setup.host_shell(wrap)` (Hermes' own local shell), records the `TerminalSetup` facts it was handed, refuses background
processes, and writes a note into the prompt only while it is the selected backend. What each test holds is main's
behaviour for a plugin terminal backend (agent/terminal_env_provider.py, the bubblewrap plugin): any non-built-in
`terminal.backend` consults the plugins' backends; one that cannot run gives no terminal rather than a run on the host;
a failure is never replaced by another backend; doctor shows its rows; setup lists it with its lines.
"""

import json
from pathlib import Path

from tests.integration.test_agent_delegation import ONE_SHOT, provider, tool_results
from tests.integration.waiting import until

from hermes.agent import Session
from hermes.core.home import Home
from hermes.plugins import Plugins
from hermes.plugins.bindings.terminal import plugin_terminals

MANIFEST = """\
[plugin]
id = "boxer"
name = "Boxer"
version = "1.0.0"
api = "1.6"

[settings.broken]
type = "boolean"
default = false

[settings.factory_fails]
type = "boolean"
default = false

[settings.background]
type = "boolean"
default = false

[[backend]]
family = "terminal"
name = "boxed"
label = "Boxed"
summary = "Every command in a box on this machine."
factory = "boxer:create"
check = "boxer:check"
doctor = "boxer:doctor"
setup = ["Every command runs in a box.", "Profile: hermes config set plugins.entries.boxer.settings.broken false"]

[[prompt]]
id = "boxed-note"
handler = "boxer:note"
"""

CODE = """\
import json
from pathlib import Path

from hermes_plugin.terminal import BackendError, DoctorRow


class Boxed:
    name = "boxed"

    def __init__(self, setup, plugin):
        self.plugin = plugin
        self.shell = setup.host_shell(lambda argv, cwd: ["env", "BOXED=yes", f"BOXED_CWD={cwd}", *argv])
        self.caps, self.scratch, self.home = self.shell.caps, self.shell.scratch, self.shell.home
        facts = {key: getattr(setup, key) for key in ("profile", "conversation", "key", "host_cwd", "configured_cwd",
                 "home_mode", "timeout", "sandbox_dir", "user_home", "scratch_dir", "staging_dirs", "write_denied",
                 "write_denied_prefixes")}
        facts["home"] = str(setup.home)
        (plugin.data_dir / "setup.json").write_text(json.dumps(facts))

    def run(self, script, *, cwd, timeout, stop, stdin=None):
        return self.shell.run(script, cwd=cwd, timeout=timeout, stop=stop, stdin=stdin)

    def start(self, script, *, cwd, pty):
        if self.plugin.settings["background"]:
            return self.shell.start(script, cwd=cwd, pty=pty)
        raise BackendError("Boxed cannot keep background processes: each command's box ends with it")

    def close(self):
        (self.plugin.data_dir / "closed").write_text("yes")


def create(setup, plugin):
    if plugin.settings["factory_fails"]:
        raise BackendError("the box could not be built: no room")
    return Boxed(setup, plugin)


def check(plugin):
    return "the box is broken (test)" if plugin.settings["broken"] else None


def doctor(plugin):
    return [DoctorRow(True, "box", "(found)"), DoctorRow(not plugin.settings["broken"], "box probe", "(ok)")]


def note(facts, plugin):
    if facts.terminal_backend != "boxed":
        return ""
    return f"Terminal sandbox: boxed (home mode {facts.terminal_home_mode})."
"""


def install(home: Path, settings: str = "") -> Path:
    folder = home / "plugins" / "boxer"
    folder.mkdir(parents=True)
    (folder / "plugin.toml").write_text(MANIFEST)
    (folder / "boxer.py").write_text(CODE)
    with (home / "config.yaml").open("a") as config:
        config.write("terminal:\n  backend: boxed\nplugins:\n  enabled: [boxer]\n"
                     + (f"  entries:\n    boxer:\n      settings:\n{settings}" if settings else ""))
    return home / "plugin-data" / "boxer"


def terminal(command: str, **extra: object) -> dict:
    return {"tool_calls": [{"name": "terminal", "arguments": {"command": command, **extra}}]}


def offered(log: Path) -> list[str]:
    body = json.loads(log.read_text().splitlines()[0])["body"]
    return [tool["function"]["name"] for tool in body.get("tools", [])]


def test_commands_run_boxed_through_hermes_shell_and_the_backend_closes_with_the_session(tmp_path: Path) -> None:
    queues = {"": [terminal("echo boxed=$BOXED; cd sub && pwd"), terminal("echo again=$BOXED; pwd"),
                   terminal("sleep 30", background=True), {"text": "done"}]}
    with provider(tmp_path, queues) as (home, environ, work, log):
        (work / "sub").mkdir()
        data = install(home.path)
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Run it.")
            first, second, background = tool_results(session)
        system = json.loads(log.read_text().splitlines()[0])["body"]["messages"][0]["content"]
    assert "boxed=yes" in first["output"] and first["output"].rstrip().endswith(str(work / "sub"))
    # Hermes' shell state carries the directory into the next box (`cd` in one command, `pwd` in the next).
    assert "again=yes" in second["output"] and second["output"].rstrip().endswith(str(work / "sub"))
    assert "Boxed cannot keep background processes" in json.dumps(background)
    assert "Terminal sandbox: boxed (home mode auto)." in system
    assert (data / "closed").read_text() == "yes"
    facts = json.loads((data / "setup.json").read_text())
    assert facts["host_cwd"] == str(work) and facts["configured_cwd"] == "" and facts["home_mode"] == "auto"
    assert facts["sandbox_dir"] == str(home.path / "sandboxes") and facts["profile"] == "default"
    assert facts["scratch_dir"] == str(home.path / "cache" / "scratch")
    assert str(home.path / "cache" / "images") in facts["staging_dirs"]
    assert str(Path(environ["HOME"]).resolve() / ".ssh") + "/" in facts["write_denied_prefixes"]
    assert str((home.path / ".env").resolve()) in facts["write_denied"]
    assert facts["key"].endswith(facts["conversation"])


def test_a_background_process_started_through_hermes_shell_is_kept_on_this_host_and_ends_with_the_session(
        tmp_path: Path) -> None:
    """A backend that hands background work to `setup.host_shell` gets Hermes' own local job back: the process tree
    is on this host, so the process table records it as such (what a later Hermes needs to reattach or end it), and
    closing the conversation ends it."""
    queues = {"": [terminal("echo started; exec sleep 300", background=True), {"text": "done"}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        install(home.path, "        background: true\n")
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Run it.")
            (started,) = tool_results(session)
            rows = json.loads((home.path / "processes.json").read_text())
        pid = started["pid"]
        assert started["exit_code"] == 0 and isinstance(pid, int)
        (row,) = [r for r in rows if r["session_id"] == started["session_id"]]
        assert row["pid_scope"] == "host" and row["host_id"]
        until(lambda: not Path(f"/proc/{pid}").exists() or _zombie(pid), why="the session's close ended it")


def _zombie(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True


def test_a_backend_that_cannot_run_gives_no_terminal(tmp_path: Path) -> None:
    queues = {"": [{"text": "no terminal here"}]}
    with provider(tmp_path, queues) as (home, environ, work, log):
        install(home.path, "        broken: true\n")
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Anything?")
        assert "terminal" not in offered(log)
        plugins = Plugins.open(home, environ)
        assert plugin_terminals(plugins).get("boxed").unavailable() == "the box is broken (test)"
        plugins.close()


def test_a_factory_that_fails_is_the_commands_error_and_nothing_runs_elsewhere(tmp_path: Path) -> None:
    queues = {"": [terminal("touch ran-on-the-host"), {"text": "done"}]}
    with provider(tmp_path, queues) as (home, environ, work, _log):
        install(home.path, "        factory_fails: true\n")
        with Session.open(home, environ=environ, cwd=work, options=ONE_SHOT) as session:
            session.run_turn("Run it.")
            (result,) = tool_results(session)
    assert "the box could not be built: no room" in json.dumps(result)
    assert not (work / "ran-on-the-host").exists()


def test_a_backend_of_a_plugin_that_is_not_enabled_is_named_with_the_fix(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    install(home)
    (home / "config.yaml").write_text("terminal:\n  backend: boxed\n")
    plugins = Plugins.open(Home.at(home), {})
    terminals = plugin_terminals(plugins)
    plugins.close()
    assert terminals.get("boxed") is None
    assert terminals.refused["boxed"] == ("terminal.backend boxed is the Boxed plugin's backend, and the plugin boxer "
                                          "is not enabled: enable it with `hermes plugins enable boxer`, or set "
                                          "terminal.backend to local. Nothing ran.")


def test_doctor_rows_and_the_setup_picker_list_the_plugin_backend(tmp_path: Path) -> None:
    from hermes.services.setup.files import Files
    from hermes.services.setup.wizard import _plugin_backends

    home = tmp_path / "home"
    home.mkdir()
    install(home)
    plugins = Plugins.open(Home.at(home), {})
    rows = plugin_terminals(plugins).get("boxed").doctor()
    plugins.close()
    assert [(r.ok, r.label, r.detail) for r in rows] == [(True, "box", "(found)"), (True, "box probe", "(ok)")]
    assert _plugin_backends(Files(home), {}) == (
        ("boxed", "Boxed - Every command in a box on this machine.",
         ("Every command runs in a box.", "Profile: hermes config set plugins.entries.boxer.settings.broken false")),)

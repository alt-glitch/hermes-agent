"""The Bubblewrap terminal backend across the upgrade, against `main`: a profile with the official plugin installed
(`<profile>/plugins/bubblewrap`, the previous plugin API, as `main` installs it), enabled and selected with
`terminal.backend: bubblewrap` runs one `hermes -z` turn through `main` and through this tree, where the shipped port
stands in for that folder. The model runs commands that touch each boundary of the sandbox.

Both sides must show the model the same sandbox: the same working directory and scratch dir, the same hidden
credential stores and Hermes home, the same read-only root and writable working directory, the same limits, the same
masked agent sockets, the same refusal of a background process and of a malformed setting, and the same prompt note.

Needs Linux with bwrap and prlimit (unprivileged user namespaces) and a checkout of NousResearch/hermes-official-plugins
(`HERMES_OFFICIAL_PLUGINS`); skipped otherwise. pytest's temporary directories must lie under /tmp (its default): every
sandbox replaces /tmp, and several cases rely on that to tell a bind from a leak (a fake HOME or a trust anchor there
is visible inside only through the backend's own binds).
"""

import json
import os
import shutil
import socket
import subprocess
from pathlib import Path

import certifi
import pytest
from tests.differential import oneshot

OFFICIAL = Path(os.environ.get("HERMES_OFFICIAL_PLUGINS", "/home/dev/workspaces/_refs/repos/hermes-official-plugins"))
PLUGIN = "bubblewrap"


def _bwrap_works() -> bool:
    bwrap = shutil.which("bwrap")
    if not bwrap or not shutil.which("prlimit"):
        return False
    return subprocess.run([bwrap, "--unshare-user", "--ro-bind", "/", "/", "true"], capture_output=True,
                          check=False).returncode == 0


pytestmark = [pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine"),
              pytest.mark.skipif(not (OFFICIAL / PLUGIN / "plugin.yaml").is_file(),
                                 reason="no checkout of hermes-official-plugins (HERMES_OFFICIAL_PLUGINS)"),
              pytest.mark.skipif(not _bwrap_works(), reason="bwrap with unprivileged user namespaces is not available")]


def _config(work_marker: str, settings: str = "", terminal: str = "") -> str:
    # `hermes -z` is single-query mode to this tree's approval policy, not to main's: trusted here so execute_code
    # runs on both sides (the policy is the core's, not the backend's).
    return (f"approvals:\n  single_query_mode: approve\n"
            f"terminal:\n  backend: bubblewrap\n  cwd: {work_marker}\n{terminal}plugins:\n  enabled: [{PLUGIN}]\n"
            + (f"  entries:\n    {PLUGIN}:\n      settings:\n{settings}" if settings else ""))


def _calls(*commands: str | dict | tuple[str, dict]) -> list[dict]:
    steps = []
    for command in commands:
        name, args = command if isinstance(command, tuple) else ("terminal", command if isinstance(command, dict)
                                                                 else {"command": command})
        steps.append({"tool_calls": [{"name": name, "arguments": args}]})
    return [*steps, {"text": "Done."}]


def _run_at(tmp_path: Path, side: str, steps: list[dict], cwd: str, monkeypatch: pytest.MonkeyPatch) -> dict:
    return _run(tmp_path, side, steps, "", monkeypatch, cwd=cwd)


def _run(tmp_path: Path, side: str, steps: list[dict], settings: str, monkeypatch: pytest.MonkeyPatch,
         cwd: str | None = None, terminal: str = "", profile_home: bool = False) -> dict:
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/fake-agent.sock")
    for name in ("TMPDIR", "TMP", "TEMP"):  # both builds then point commands at the profile's scratch dir
        monkeypatch.delenv(name, raising=False)

    def prepare(work: Path) -> None:
        home = work.parent / "home"
        shutil.copytree(OFFICIAL / PLUGIN, home / "plugins" / PLUGIN,
                        ignore=shutil.ignore_patterns("tests", "__pycache__", ".pytest_cache"))
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        (work / "notes.txt").write_text("hello\n")
        if profile_home:
            (home / "home").mkdir()

    work = tmp_path / side / "work"
    code, _out, requests = oneshot.invoke(side, tmp_path, "Look around.", steps,
                                          _config(cwd or str(work), settings, terminal), prepare)
    assert code == 0, side
    home = tmp_path / side / "home"
    results = []
    for message in requests[-1]["messages"]:
        if message["role"] != "tool":
            continue
        body = json.loads(message["content"])
        keys = ("output", "exit_code", "error", "content", "bytes_written", "status")
        text = json.dumps({k: body.get(k) for k in keys if body.get(k) is not None})
        for raw, token in ((str(home.resolve()), "$HERMES_HOME"), (str(home), "$HERMES_HOME")):
            text = text.replace(raw, token)
        results.append(json.loads(text))
    system = requests[0]["messages"][0]["content"]
    note = next((line for line in system.splitlines() if line.startswith("Terminal sandbox: bubblewrap")), None)
    return {"results": results, "note": note, "made": sorted(p.name for p in work.iterdir())}


def _both(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, steps: list[dict], settings: str = "") -> tuple[dict, dict]:
    return (_run(tmp_path, "main", steps, settings, monkeypatch), _run(tmp_path, "ours", steps, settings, monkeypatch))


# main made and bound `images` and `composer-pastes` in the Hermes home for chat inputs; this Hermes stages them in
# `attachments` and `cache/*` (TerminalSetup.staging_dirs), so those two empty mount points exist on main's side only
# (PORTING.md). Listings of the Hermes home leave out exactly those two names on both sides.
NOT_MAINS_STAGING = "grep -vx -e images -e composer-pastes"


def test_the_sandbox_shows_the_model_what_main_showed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    steps = _calls(
        "pwd; cat notes.txt; echo tmp=$TMPDIR",
        "touch made-here && ls made-here; touch /etc/hermes-probe 2>&1; echo root=$?",
        f"ls ~/.ssh 2>&1; echo ssh=$?; ls \"$HERMES_HOME\" 2>&1 | {NOT_MAINS_STAGING} | head -3; echo hh=$?",
        "echo sock=${SSH_AUTH_SOCK:-none}; ulimit -v; ulimit -t",
        "echo scratch > \"$TMPDIR/mine.txt\" && cat \"$TMPDIR/mine.txt\"; ls /tmp | wc -l",
        "cd /usr && pwd",
        "pwd",
        {"command": "sleep 5", "background": True},
    )
    main, ours = _both(tmp_path, monkeypatch, steps)
    assert len(main["results"]) == 8
    for index, (theirs, mine) in enumerate(zip(main["results"], ours["results"], strict=True)):
        if index == 7:  # the background refusal: each build's launcher words around the backend's reason
            refusal = "background processes are not"
            assert refusal in json.dumps(theirs) and refusal in json.dumps(mine)
            continue
        assert mine == theirs, index
    assert "hello" in main["results"][0]["output"] and "Read-only file system" in main["results"][1]["output"]
    assert "sock=none" in main["results"][3]["output"]
    assert ours["made"] == main["made"] == ["made-here", "notes.txt"]
    assert main["note"] is not None and ours["note"] == main["note"]


@pytest.mark.parametrize("settings", [
    "        profile: restricted\n",
    "        profile: Workspace\n        memory_mb: 1024\n        cpu_seconds: 0\n",
    "        profile: sandboxed\n",
    "        memory_mb: -5\n",
])
def test_settings_shape_the_sandbox_or_refuse_it_as_main_did(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                             settings: str) -> None:
    steps = _calls("touch made-here 2>&1; echo w=$?; ulimit -v; ulimit -t; "
                   "getent hosts localhost >/dev/null; echo n=$?")
    main, ours = _both(tmp_path, monkeypatch, steps, settings)
    assert ours["results"] == main["results"]
    assert ours["note"] == main["note"]


def test_code_and_the_file_tools_run_inside_the_sandbox_as_on_main(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    # Where the script runs differs by build (main: its staging dir on a non-local backend; here: the session's
    # directory), which is the code tool's, not the backend's: the script reports only what the sandbox decides.
    code = ("import os\nhh = os.environ['HERMES_HOME']\nprint(os.path.isdir(hh) and bool(os.listdir(hh)))\n"
            "try:\n    open('/usr/hermes-probe', 'w')\nexcept OSError as e:\n    print(type(e).__name__, e.errno)\n"
            "print(os.path.exists(os.path.expanduser('~/.ssh')))")
    steps = _calls(("execute_code", {"code": code}),
                   ("read_file", {"path": "notes.txt"}),
                   ("write_file", {"path": "written.txt", "content": "from the file tool\n"}),
                   "cat written.txt",
                   ("write_file", {"path": "/usr/hermes-probe.txt", "content": "x"}))
    main, ours = _both(tmp_path, monkeypatch, steps)
    assert len(main["results"]) == 5
    assert ours["results"][:4] == main["results"][:4]
    assert "from the file tool" in main["results"][3]["output"]
    # The refused write: the sandbox's read-only root on both sides, in each build's file-tool words.
    assert "Read-only file system" in main["results"][4]["error"]
    assert "Read-only file system" in ours["results"][4]["error"]


def test_a_working_directory_of_root_is_refused_as_main_refused_it(tmp_path: Path,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    steps = _calls("touch /made-at-root; echo hi")
    main = _run_at(tmp_path, "main", steps, "/", monkeypatch)
    ours = _run_at(tmp_path, "ours", steps, "/", monkeypatch)
    assert "terminal.cwd must not be /" in json.dumps(main["results"]), main["results"]
    assert ours["results"] == main["results"]


def _fake_home(root: Path) -> Path:
    """A home directory with what the HOME policy decides on: an allowlisted rc file, credential stores, an unknown
    dot entry, a nested config dir, a plain folder and one with keys."""
    home = root / "account"
    for folder in (".ssh", ".zz-tool", ".config/nvim", ".config/secret-app", "Documents/keys", "projects", "ro-data",
                   "rw-data"):
        (home / folder).mkdir(parents=True, exist_ok=True)
    # main sourced the rc files into its shell snapshot and unset the agent socket in front of every command.
    (home / ".bashrc").write_text("# rc\nexport SSH_AUTH_SOCK=/tmp/from-rc.sock\n")
    (home / ".ssh" / "id_rsa").write_text("PRIVATE\n")
    (home / ".zz-tool" / "conf").write_text("zz\n")
    (home / ".config" / "nvim" / "init.vim").write_text("set nu\n")
    (home / "Documents" / "keys" / "key.txt").write_text("KEY\n")
    (home / "ro-data" / "in.txt").write_text("ro\n")
    link = home / "swap-link"  # a read-only bind whose source a sandbox could swap (it leads into rw-data)
    if not link.is_symlink():
        link.symlink_to(home / "rw-data")
    return home


LOOK = ("cd ~ && ls -A | tr '\\n' ' '; echo; ls -A .config 2>&1 | tr '\\n' ' '; echo; cat .bashrc .ssh/id_rsa "
        ".zz-tool/conf Documents/keys/key.txt .config/nvim/init.vim 2>&1; ls ro-data rw-data 2>&1; "
        "touch rw-data/w ro-data/w 2>&1; echo sock=${SSH_AUTH_SOCK:-none}; echo done")


@pytest.mark.parametrize("settings", [
    "",
    "        home_allow: ['.zz-tool']\n        hide: ['~/Documents/keys']\n",
    "        home_default_deny: ALL\n",
    "        binds: [{src: '$H/ro-data'}, {src: '$H/rw-data', readonly: false}, {src: '$H/.ssh', dest: /opt/ssh}]\n",
    "        home_allow: ['.ssh']\n",
    "        binds: [{src: '$H/rw-data', readonly: false}, {src: '$H/swap-link'}]\n",
    "        binds: [{src: '$H/ro-data', dest: '$H/projects/mounted'}]\n        profile: restricted\n",
    "        binds: [{src: '$H/missing-dir'}]\n",
    "        hide: ['projects', '/etc/hostname']\n        home_allow: ['.config/secret-app']\n",
])
def test_the_home_policy_and_binds_match_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settings: str) -> None:
    home = _fake_home(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    steps = _calls(LOOK, "ls /opt/ssh ~/projects/mounted 2>&1; cat /etc/hostname 2>&1 | wc -c; echo end")
    settings = settings.replace("$H", str(home))
    main = _run(tmp_path, "main", steps, settings, monkeypatch)
    (home / "rw-data" / "w").unlink(missing_ok=True)  # the home is shared: each side starts from the same one
    ours = _run(tmp_path, "ours", steps, settings, monkeypatch)
    assert ours["results"] == main["results"]
    assert ours["note"] == main["note"]
    if not settings:
        output = main["results"][0]["output"]
        assert "PRIVATE" not in output and "# rc" in output and "\nzz\n" not in output and "sock=none" in output


def test_a_dot_link_into_the_writable_directory_is_refused_as_main_refused_it(tmp_path: Path,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fake_home(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    rc = home / ".bashrc"  # an allowlisted rc file linked into the working directory, which commands can write
    rc.unlink()
    rc.symlink_to(tmp_path / "main" / "work" / "dotbashrc")
    main = _run(tmp_path, "main", _calls("echo hi"), "", monkeypatch)
    rc.unlink()
    rc.symlink_to(tmp_path / "ours" / "work" / "dotbashrc")
    ours = _run(tmp_path, "ours", _calls("echo hi"), "", monkeypatch)
    assert ".bashrc in the home directory is a symlink" in json.dumps(main["results"]), main["results"]
    assert json.dumps(ours["results"]).replace("/ours/", "/main/") == json.dumps(main["results"])


def test_the_profile_home_is_bound_writable_as_main_bound_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fake_home(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    # Only what the backend decides: the profile home bound read-write over the hidden Hermes home. (Which HOME
    # commands get under terminal.home_mode: profile is the terminal's own setting: this tree keeps the account's.)
    steps = _calls(f"touch \"$HERMES_HOME/home/made\" && ls \"$HERMES_HOME/home\"; "
                   f"ls \"$HERMES_HOME\" | {NOT_MAINS_STAGING}")
    results = []
    for side in ("main", "ours"):
        results.append(_run(tmp_path, side, steps, "", monkeypatch, terminal="  home_mode: profile\n",
                            profile_home=True))
    main, ours = results
    assert "made" in main["results"][0]["output"], main["results"]
    assert ours["results"] == main["results"] and ours["note"] == main["note"]


def _trust_anchors(root: Path, home: Path) -> None:
    # Real bundles: Hermes' own HTTP client reads SSL_CERT_FILE too, on both sides.
    anchors = root / "anchors"  # under /tmp, which every sandbox replaces: shown only through a bind
    anchors.mkdir(exist_ok=True)
    (home / "certs").mkdir(exist_ok=True)
    for path in (anchors / "ca.pem", home / "certs" / "ca.pem", home / ".zz-tool" / "ca.pem", home / ".ssh" / "ca.pem"):
        shutil.copyfile(certifi.where(), path)
    link = anchors / "into-ssh.pem"
    if not link.is_symlink():
        link.symlink_to(home / ".ssh" / "ca.pem")


@pytest.mark.parametrize(("variables", "settings", "shown"), [
    # Only Hermes' own Python environment may be bound back out of a hidden path; a `hide` entry is a credential
    # store to the guard, so a bundle under it is refused like one in ~/.ssh.
    ({"SSL_CERT_FILE": "$H/certs/ca.pem", "SSL_CERT_DIR": "$H/certs"}, "        hide: ['certs']\n", False),
    ({"SSL_CERT_FILE": "$R/anchors/ca.pem"}, "", False),  # /tmp is private to each command but not a hidden path
    ({"SSL_CERT_FILE": "$H/.zz-tool/ca.pem"}, "", False),
    ({"SSL_CERT_FILE": "$H/.zz-tool/ca.pem"}, "        home_allow: ['.zz-tool']\n", True),
    ({"REQUESTS_CA_BUNDLE": "$R/anchors/into-ssh.pem"}, "", False),
    ({"SSL_CERT_FILE": "$H/certs/missing.pem", "SSL_CERT_DIR": "$H/certs/ca.pem"}, "        hide: ['certs']\n", False),
], ids=["under-hide", "under-private-tmp", "hidden-dot-entry", "allowed-dot-entry", "link-into-credentials",
        "missing-and-wrong-kind"])
def test_trust_anchors_the_mounts_hide_stay_hidden_as_on_main(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variables: dict[str, str], settings: str, shown: bool) -> None:
    home = _fake_home(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    _trust_anchors(tmp_path, home)
    for name, value in variables.items():
        monkeypatch.setenv(name, value.replace("$R", str(tmp_path)).replace("$H", str(home)))
    steps = _calls("for v in SSL_CERT_FILE SSL_CERT_DIR REQUESTS_CA_BUNDLE; do eval p=\\${$v:-}; "
                   "[ -n \"$p\" ] && { echo \"$v\"; cat \"$p\" 2>&1 || ls \"$p\" 2>&1; }; done; echo end")
    main, ours = _both(tmp_path, monkeypatch, steps, settings)
    assert ours["results"] == main["results"]
    output = main["results"][0]["output"]
    assert ("BEGIN CERTIFICATE" in output) is shown, output


def test_binds_may_name_a_unix_socket_and_a_fifo_as_on_main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = _fake_home(tmp_path)
    monkeypatch.setenv("HOME", str(home))
    fifo, sock_path = home / "ro-data" / "pipe", home / "ro-data" / "s.sock"
    if not fifo.exists():
        os.mkfifo(fifo)
    listener = socket.socket(socket.AF_UNIX)
    try:
        if not sock_path.exists():
            listener.bind(str(sock_path))
        settings = f"        binds: [{{src: '{fifo}'}}, {{src: '{sock_path}'}}]\n"
        steps = _calls(f"test -p {fifo} && echo fifo; test -S {sock_path} && echo socket; echo end")
        main, ours = _both(tmp_path, monkeypatch, steps, settings)
    finally:
        listener.close()
    assert ours["results"] == main["results"]
    assert "fifo\nsocket" in main["results"][0]["output"], main["results"]

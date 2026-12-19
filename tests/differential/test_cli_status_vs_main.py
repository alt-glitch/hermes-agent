"""`hermes status`, `doctor` and `tools` read forms, differential: the same prepared home through main
and through new code.

Homes: fresh, a config.yaml naming a custom endpoint, the same with a `.env`. New code runs first on
its own copy and must leave the home and the user's home directory exactly as they were; main runs
on a second copy (main writes caches, logs, a SOUL.md and launchers there: an intended difference).
stdout and the exit code must be identical. A form this build does not have yet exits 69 and the
case is skipped with its reason.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from main_tree import CHECKOUT, environment, hermes, requires_main

NEW = Path(sys.executable).parent / "hermes"
CAPTURE = {"COLUMNS": "100", "NO_COLOR": "1", "TERM": "dumb", "LC_ALL": "C.UTF-8", "TZ": "UTC", "PATH": "/usr/bin:/bin"}
pytestmark = requires_main

CUSTOM = "model:\n  provider: custom\n  default: qwen3-coder\n  base_url: http://127.0.0.1:9/v1\n"
HOMES = {
    "fresh": {},
    "custom": {"config.yaml": CUSTOM},
    "custom-dotenv": {"config.yaml": CUSTOM, ".env": "OPENROUTER_API_KEY=sk-or-xyz\nFOO=bar\n"},
    "custom-acked": {"config.yaml": CUSTOM + "security:\n  acked_advisories: [shai-hulud-2026-05]\n"},
}
FORMS = [["status"], ["status", "--full"], ["status", "--deep"], ["tools", "list"],
         ["tools", "list", "--platform", "telegram"], ["tools"], ["tools", "--summary"]]


def run(argv: list[str], root: Path, new: bool, environ: dict[str, str] | None = None) -> tuple[str, str, int]:
    env = dict(CAPTURE, HOME=str(root / "u"), HERMES_HOME=str(root / "h"))
    if argv == ["status", "--deep"]:
        # A disposable key must never reach an external service, even in main.
        env.update(HTTPS_PROXY="http://127.0.0.1:9", HTTP_PROXY="http://127.0.0.1:9")
    env.update(environ or {})
    if new:
        command, cwd = [str(NEW), *argv], Path(__file__).resolve().parents[2]
    else:
        base = environment()
        command, cwd = [str(hermes()), *argv], CHECKOUT
        env.update({k: base[k] for k in ("PYTHONPATH", "__HERMES_ACTIVATED", "HERMES_RUNTIME_DIR")})
    done = subprocess.run(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=180, check=False)
    return done.stdout, done.stderr, done.returncode


def prepare(root: Path, files: dict[str, str]) -> Path:
    (root / "h").mkdir(parents=True)
    (root / "u").mkdir()
    for name, text in files.items():
        (root / "h" / name).write_text(text)
    return root


def tree(root: Path) -> dict[str, bytes | None]:
    found: dict[str, bytes | None] = {}
    for dirpath, dirs, files in os.walk(root):
        found.update({os.path.join(dirpath, d): None for d in dirs})
        found.update({os.path.join(dirpath, f): Path(dirpath, f).read_bytes() for f in files})
    return found


@pytest.mark.parametrize("argv", FORMS, ids=" ".join)
@pytest.mark.parametrize("name", list(HOMES))
def test_read_form_matches_main(name: str, argv: list[str], tmp_path: Path) -> None:
    ours = prepare(tmp_path / "new", HOMES[name])
    before = tree(ours)
    new = run(argv, ours, new=True)
    assert tree(ours) == before, "new code changed the home"
    if new[2] == 69:
        pytest.skip(new[1].strip())
    if argv in (["status", "--full"], ["status", "--deep"]):
        # Full reports include absolute auth paths. Only main may dirty the synthetic
        # fixture, and only after the no-write assertion above.
        old = run(argv, ours, new=False)
        assert new[2] == old[2] == 0
        for output, checkout in ((new[0], Path(__file__).resolve().parents[2]), (old[0], CHECKOUT)):
            assert f"  Project:      {checkout}\n" in output
            assert f"    Auth file:  {ours / 'h' / 'auth.json'}\n" in output
            assert f"    Auth file:  {ours / 'u' / '.qwen' / 'oauth_creds.json'}\n" in output
        expected = old[0].replace(f"  Project:      {CHECKOUT}\n",
                                  f"  Project:      {Path(__file__).resolve().parents[2]}\n", 1)
        assert new[0] == expected
        return
    theirs = tmp_path / "old"
    shutil.copytree(ours, theirs)
    old = run(argv, theirs, new=False)
    assert (new[0], new[2]) == (old[0], old[2])


# Sections that describe the install rather than the home: this build's own packages, trust store,
# launcher, pm records, tool registry and Relay runtime are not main's.
INSTALL_SECTIONS = {"SSL / CA Certificates", "Required Packages", "Command Installation", "External Tools",
                    "Tool Availability", "NeMo Relay Plugins"}


def doctor_sections(text: str) -> list[tuple[str, list[str]]]:
    """Each `◆` section with its rows, up to the summary rule; the install sections' rows dropped."""
    sections: list[tuple[str, list[str]]] = []
    for line in text.split("─" * 60)[0].splitlines():
        if line.startswith("◆ "):
            sections.append((line[2:], []))
        elif sections and line.strip() and sections[-1][0] not in INSTALL_SECTIONS:
            sections[-1][1].append(line.split("\r")[-1])
    return sections


REMOTE = "model:\n  default: m\n  base_url: https://llm.example.com/v1\n"
# A remote `model.base_url` under no provider or `auto` is not a custom endpoint in main (#14676, #119105): the
# provider `auto` picks answers the credential row. A local-server alias trusts its LAN URL.
DOCTOR_HOMES = {
    **HOMES,
    "remote-url-no-provider": {"config.yaml": REMOTE},
    "remote-url-no-provider-key": {"config.yaml": REMOTE, ".env": "OPENROUTER_API_KEY=sk-or-xyz\n"},
    "remote-url-auto": {"config.yaml": REMOTE + "  provider: auto\n"},
    "remote-url-auto-key": {"config.yaml": REMOTE + "  provider: auto\n", ".env": "OPENROUTER_API_KEY=sk-or-xyz\n"},
    "ollama-lan": {"config.yaml": "model:\n  provider: ollama\n  default: llama3\n"
                                  "  base_url: http://192.168.1.20:11434/v1\n", ".env": ""},
    "llamacpp-no-url": {"config.yaml": "model:\n  provider: llamacpp\n  default: q\n", ".env": ""},
}


@pytest.mark.parametrize("name", list(DOCTOR_HOMES))
def test_doctor_matches_main_on_the_home(name: str, tmp_path: Path) -> None:
    """The home is one main has run in once (main seeds its folders and SOUL.md on any start; this
    build's doctor writes nothing). PATH holds only what main's launcher script needs: `gh auth
    status` would write gh's own state under the user's home."""
    (tmp_path / "bin").mkdir()
    for tool in ("realpath", "dirname"):
        (tmp_path / "bin" / tool).symlink_to(shutil.which(tool) or tool)
    path = {"PATH": str(tmp_path / "bin")}
    seeded = prepare(tmp_path / "seeded", DOCTOR_HOMES[name])
    run(["doctor"], seeded, False, path)
    ours, theirs = tmp_path / "new", tmp_path / "old"
    shutil.copytree(seeded, ours, symlinks=True)
    shutil.copytree(seeded, theirs, symlinks=True)
    before = tree(ours)
    new = run(["doctor"], ours, True, path)
    assert tree(ours) == before, "new code changed the home"
    if new[2] == 69:
        pytest.skip(new[1].strip())
    old = run(["doctor"], theirs, False, path)
    mine = doctor_sections(new[0].replace(str(ours), "<ROOT>"))
    assert mine == doctor_sections(old[0].replace(str(theirs), "<ROOT>"))


ACKS = [["doctor", "--ack", "shai-hulud-2026-05"], ["doctor", "--ack", "nope"], ["doctor", "--ack", ""],
        ["--ignore-user-config", "doctor", "--ack", "shai-hulud-2026-05"]]
ACK_HOMES = {**HOMES,
             "odd-list": {"config.yaml": "security:\n  acked_advisories: not-a-list\n  redact_secrets: false\n"},
             "other-acks": {"config.yaml": "# mine\nsecurity:\n  acked_advisories: [older-one]\n"}}


def settings(home: Path) -> dict:
    """config.yaml's data without the version stamp main adds on every write (an intended difference)."""
    from hermes.core.config.yaml import parse

    path = home / "config.yaml"
    data = parse(path.read_text()) if path.exists() else {}
    data.pop("_config_version", None)
    return data


@pytest.mark.parametrize("argv", ACKS, ids=" ".join)
@pytest.mark.parametrize("name", list(ACK_HOMES))
def test_doctor_ack_matches_main(name: str, argv: list[str], tmp_path: Path) -> None:
    results = []
    for new in (True, False):
        root = prepare(tmp_path / ("new" if new else "old"), ACK_HOMES[name])
        out, err, code = run(argv, root, new)
        if code == 69:  # `--ack ""` is the full diagnostic run in main
            pytest.skip(err.strip())
        # `--ack ""` is the full diagnostic run, whose report lists each build's own packages and checks
        # (`tests/integration/test_cli_doctor.py` and compat's battery judge it): here only that it acks
        # nothing and exits as main does.
        results.append((None if argv[-1] == "" else out, code, settings(root / "h")))
    assert results[0] == results[1]


OPENROUTER = "model:\n  provider: openrouter\n  default: anthropic/claude-sonnet-4\n"
JOBS = ('{"jobs": [{"id": "a", "enabled": true}, {"id": "b", "enabled": false}, {"id": "c"}]}')
# (files in the home, the launch environment): one case per line `hermes status` prints.
STATUS_HOMES: dict[str, tuple[dict[str, str], dict[str, str]]] = {
    "custom-openai-key": ({"config.yaml": CUSTOM, ".env": "OPENAI_API_KEY=sk-x\n"}, {}),
    "openrouter-key": ({"config.yaml": OPENROUTER, ".env": "OPENROUTER_API_KEY=sk-or-x\n"}, {}),
    "openrouter-no-key": ({"config.yaml": OPENROUTER}, {}),
    "openrouter-key-in-shell": ({"config.yaml": OPENROUTER}, {"OPENROUTER_API_KEY": "sk-or-x"}),
    "anthropic-key": ({"config.yaml": "model:\n  provider: anthropic\n  default: claude-sonnet-4-5\n",
                       ".env": "ANTHROPIC_API_KEY=sk-ant-x\n"}, {}),
    "auto-with-deepseek-key": ({"config.yaml": "model: deepseek-chat\n", ".env": "DEEPSEEK_API_KEY=sk-x\n"}, {}),
    "provider-from-env": ({".env": "HERMES_INFERENCE_PROVIDER=nous\n"}, {}),
    "unknown-provider": ({"config.yaml": "model:\n  provider: nosuch\n  default: m\n"}, {}),
    "custom-without-url": ({"config.yaml": "model:\n  provider: custom\n  default: m\n"}, {}),
    "openrouter-over-base-url": ({"config.yaml": OPENROUTER + "  base_url: http://127.0.0.1:9/v1\n",
                                  ".env": "OPENROUTER_API_KEY=sk-or-x\n"}, {}),
    "telegram": ({"config.yaml": CUSTOM, ".env": "TELEGRAM_BOT_TOKEN=123:abc\n"}, {}),
    "telegram-block-no-token": ({"config.yaml": CUSTOM + "telegram:\n  reply_to_mode: all\n"}, {}),
    # A core platform (webhook) is named by its id, a bundled-plugin one (Telegram) by its label.
    "webhook-and-telegram": ({"config.yaml": CUSTOM + "platforms:\n  webhook:\n    enabled: true\n",
                              ".env": "TELEGRAM_BOT_TOKEN=123:abc\n"}, {}),
    "jobs": ({"config.yaml": CUSTOM, "cron/jobs.json": JOBS}, {}),
    "jobs-unreadable": ({"config.yaml": CUSTOM, "cron/jobs.json": "{not json"}, {}),
    "paused": ({"config.yaml": CUSTOM, "ESTOP": '{"reason": "maintenance", "engaged_at": "2026-12-10"}'}, {}),
    "paused-no-reason": ({"config.yaml": CUSTOM, "ESTOP": ""}, {}),
    "dashboard-gateway": ({"config.yaml": CUSTOM + "dashboard:\n  sessions: gateway\n"}, {}),
}


def prepare_files(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / "h" / name).parent.mkdir(parents=True, exist_ok=True)
        (root / "h" / name).write_text(text)
    return root


# The model layer's `resolve` picks DeepSeek from DEEPSEEK_API_KEY under `model: deepseek-chat` (and
# names the model deepseek-flash); main's turn finds no provider there ("not connected to any AI
# provider"), and its status says `Provider: Auto`. Status reports the rewrite's turn, as it must.
RESOLVER_DIFFERS = {"auto-with-deepseek-key"}


@pytest.mark.parametrize("name", [pytest.param(n, marks=pytest.mark.xfail(reason="the resolver differs from main's"))
                                  if n in RESOLVER_DIFFERS else n for n in STATUS_HOMES])
def test_status_matches_main(name: str, tmp_path: Path) -> None:
    """Every line of the summary, for homes that exercise each line. A home whose answer this build
    cannot state honestly exits 69 (named in the skip reason) and is not compared."""
    files, environ = STATUS_HOMES[name]
    ours = prepare(tmp_path / "new", {})
    prepare_files(ours, files)
    before = tree(ours)
    new = run(["status"], ours, True, environ)
    assert tree(ours) == before, "new code changed the home"
    if new[2] == 69:
        pytest.skip(new[1].strip())
    theirs = tmp_path / "old"
    shutil.copytree(ours, theirs)
    old = run(["status"], theirs, False, environ)
    assert (new[0], new[2]) == (old[0], old[2])


@pytest.mark.parametrize(("variables", "settings"), [
    ({}, ""),
    ({"AWS_ACCESS_KEY_ID": "synthetic-id"}, ""),
    ({"AWS_ACCESS_KEY_ID": "synthetic-id", "AWS_SECRET_ACCESS_KEY": "test-only"}, ""),
    ({"AWS_PROFILE": "synthetic-account"}, ""),
    ({"AWS_BEARER_TOKEN_BEDROCK": "test-only"}, ""),
    ({"AWS_CONTAINER_CREDENTIALS_FULL_URI": "http://127.0.0.1:9/"}, ""),
    ({"AWS_WEB_IDENTITY_TOKEN_FILE": "/no-such-file"}, ""),
    ({"GOOGLE_APPLICATION_CREDENTIALS": "present"}, ""),
    ({"GOOGLE_APPLICATION_CREDENTIALS": "missing"}, ""),
    ({"VERTEX_CREDENTIALS_PATH": "present"}, ""),
    ({"VERTEX_PROJECT_ID": "synthetic-project"}, ""),
    ({}, "vertex:\n  project_id: synthetic-project\n"),
    ({"AWS_PROFILE": "synthetic-account", "VERTEX_PROJECT_ID": "synthetic-project"}, ""),
    ({"AWS_PROFILE": "synthetic-account", "VERTEX_PROJECT_ID": "synthetic-project"},
     "model_catalog:\n  excluded_providers: [bedrock, vertex]\n"),
])
def test_status_lists_cloud_configuration_without_switching_routes_or_using_it(
        tmp_path: Path, variables: dict[str, str], settings: str) -> None:
    answers = []
    for side in ("old", "new"):
        root = prepare(tmp_path / side, {"config.yaml": CUSTOM + settings})
        aws = root / "u/.aws"
        aws.mkdir()
        (aws / "credentials").write_text("[default]\naws_access_key_id=synthetic\naws_secret_access_key=test-only\n")
        adc = root / "u/.config/gcloud/application_default_credentials.json"
        adc.parent.mkdir(parents=True)
        adc.write_text('{"project_id":"test-only"}')
        env = {"AWS_EC2_METADATA_DISABLED": "true", **variables}
        for key in ("GOOGLE_APPLICATION_CREDENTIALS", "VERTEX_CREDENTIALS_PATH"):
            if key in env:
                env[key] = str(adc if env[key] == "present" else root / "missing")
        before = tree(root)
        out, err, code = run(["status"], root, side == "new", env)
        assert code == 0, err
        assert "test-only" not in out + err
        assert "Provider:     custom" in out
        if side == "new":
            assert tree(root) == before
        answers.append(out)
    assert answers[0] == answers[1]


@pytest.mark.parametrize("location", ["default", "override", "missing"])
def test_status_with_a_codex_home(location: str, tmp_path: Path) -> None:
    """A CLI home alone does not mean this profile has connected its Codex provider."""
    def status(root: Path, new: bool) -> tuple[str, str, int]:
        prepare(root, {})
        folder = root / "u" / (".codex" if location == "default" else "other")
        if location != "missing":
            folder.mkdir()
            (folder / "auth.json").write_text('{"tokens":{"access_token":"synthetic","refresh_token":"sample"}}')
        env = {} if location == "default" else {"CODEX_HOME": str(folder)}
        before = tree(root)
        result = run(["status"], root, new, env)
        if new:
            assert tree(root) == before
        return result

    new = status(tmp_path / "new", True)
    old = status(tmp_path / "old", False)
    assert new[2] == old[2] == 0
    assert new[0] == old[0]


@pytest.mark.parametrize("argv", [["status"], ["status", "--full"], ["status", "--deep"],
                                  ["config", "show"], ["config", "get", "OPENROUTER_API_KEY"]], ids=" ".join)
def test_read_forms_explain_a_profile_run_by_a_plugin(argv: list[str], tmp_path: Path) -> None:
    root = prepare(tmp_path, {"config.yaml": CUSTOM, ".env": "OPENROUTER_API_KEY=sk-or-marked-home\n"})
    prepare_files(root, {"profiles_run_elsewhere/default.json": '{"plugin": "remote-test"}'})
    before = tree(root)
    new = run(argv, root, new=True)
    assert tree(root) == before
    old = run(argv, root, new=False)
    assert new[2] == old[2]
    expected = old[0]
    if argv != ["config", "get", "OPENROUTER_API_KEY"]:
        assert new[2] == 0
        assert "the 'remote-test' plugin runs its backend" in expected
        if argv != ["status"]:
            label = "  Project:      " if argv[0] == "status" else "  Install:      "
            here = Path(__file__).resolve().parents[2]
            assert f"{label}{here}\n" in new[0]
            assert f"{label}{CHECKOUT}\n" in expected
            expected = expected.replace(f"{label}{CHECKOUT}\n", f"{label}{here}\n", 1)
    assert new[0] == expected
    assert "sk-or-marked-home" not in new[0] + new[1]


def test_status_for_an_unmarked_sibling_still_reads_its_keys(tmp_path: Path) -> None:
    root = prepare(tmp_path, {"config.yaml": CUSTOM, ".env": "TELEGRAM_BOT_TOKEN=123:test\n"})
    prepare_files(root, {"profiles_run_elsewhere/other.json": ""})
    before = tree(root)
    new = run(["status"], root, new=True)
    assert tree(root) == before
    old = run(["status"], root, new=False)
    assert new[2] == old[2] == 0
    assert "Telegram" in new[0] and new[0] == old[0]


LOGINCTL = {
    "lingers": "echo yes",
    "does-not-linger": "echo no",
    "odd-answer": "echo maybe",
    "refuses": "echo 'Failed to get user: No such user' >&2; exit 1",
}  # (no "loginctl missing" case: main's launcher puts the system's own directories back on PATH)


@pytest.mark.parametrize("unit", ["hermes-gateway.service", "hermes-gateway-other.service"])
@pytest.mark.parametrize("answer", list(LOGINCTL))
def test_doctor_gateway_service_linger_matches_main(answer: str, unit: str, tmp_path: Path) -> None:
    """With the host gateway's systemd user unit installed, the "Gateway Service" section reads `loginctl`'s
    Linger as main's does (a stand-in `loginctl` on PATH); another profile's unit alone adds no section."""
    (tmp_path / "bin").mkdir()
    for tool in ("realpath", "dirname"):
        (tmp_path / "bin" / tool).symlink_to(shutil.which(tool) or tool)
    (tmp_path / "bin" / "loginctl").write_text(f"#!/bin/sh\n{LOGINCTL[answer]}\n")
    (tmp_path / "bin" / "loginctl").chmod(0o755)
    path = {"PATH": str(tmp_path / "bin"), "USER": "someone"}
    seeded = prepare(tmp_path / "seeded", {})
    units = seeded / "u" / ".config" / "systemd" / "user"
    units.mkdir(parents=True)
    (units / unit).write_text("[Unit]\nDescription=stand-in\n")
    run(["doctor"], seeded, False, path)
    ours, theirs = tmp_path / "new", tmp_path / "old"
    shutil.copytree(seeded, ours, symlinks=True)
    shutil.copytree(seeded, theirs, symlinks=True)
    new = run(["doctor"], ours, True, path)
    old = run(["doctor"], theirs, False, path)
    mine = doctor_sections(new[0].replace(str(ours), "<ROOT>"))
    assert mine == doctor_sections(old[0].replace(str(theirs), "<ROOT>"))
    assert ("Gateway Service" in dict(mine)) == (unit == "hermes-gateway.service")


PLUGINS_OFF = {
    "reasons": "plugins:\n  disabled: [foo, bar]\n  disabled_by_update:\n    foo:\n      reason: needs numpy 3\n"
               "    bar: {}\n    baz:\n      reason: no longer disabled\n",
    "not-disabled": "plugins:\n  disabled_by_update:\n    foo:\n      reason: x\n",
}


@pytest.mark.parametrize("name", list(PLUGINS_OFF))
def test_doctor_plugins_turned_off_by_an_update_matches_main(name: str, tmp_path: Path) -> None:
    """config.yaml's `plugins.disabled_by_update` record: a section of the plugins still disabled, each with its
    reason, and the summary's manual step to turn it back on; a record of plugins no longer disabled says
    nothing."""
    (tmp_path / "bin").mkdir()
    for tool in ("realpath", "dirname"):
        (tmp_path / "bin" / tool).symlink_to(shutil.which(tool) or tool)
    path = {"PATH": str(tmp_path / "bin")}
    seeded = prepare(tmp_path / "seeded", {"config.yaml": PLUGINS_OFF[name]})
    run(["doctor"], seeded, False, path)
    ours, theirs = tmp_path / "new", tmp_path / "old"
    shutil.copytree(seeded, ours, symlinks=True)
    shutil.copytree(seeded, theirs, symlinks=True)
    new = run(["doctor"], ours, True, path)
    old = run(["doctor"], theirs, False, path)
    mine = doctor_sections(new[0].replace(str(ours), "<ROOT>"))
    assert mine == doctor_sections(old[0].replace(str(theirs), "<ROOT>"))
    step = "Plugin 'foo' was turned off by an update; a later update retries it, or run: hermes plugins enable foo"
    assert (step in new[0], "Plugins Turned Off by an Update" in dict(mine)) == (step in old[0], name == "reasons")


SSH_HOMES = {
    "answers": ("terminal:\n  backend: ssh\n  ssh_host: box.example.test\n  ssh_user: me\n", "exit 0"),
    "refuses": ("terminal:\n  backend: ssh\n  ssh_host: box.example.test\n  ssh_user: me\n  ssh_port: 2222\n",
                "exit 255"),
    "no-host": ("terminal:\n  backend: ssh\n", "exit 0"),
}


@pytest.mark.parametrize("name", list(SSH_HOMES))
def test_doctor_ssh_backend_matches_main(name: str, tmp_path: Path) -> None:
    """With the ssh terminal backend chosen: the host named, a batch-mode `ssh ... echo ok` through a stand-in
    `ssh` on PATH (it records its words), and the same rows as main; an unconfigured host fails with main's
    setup step."""
    config, answer = SSH_HOMES[name]
    (tmp_path / "bin").mkdir()
    for tool in ("realpath", "dirname"):
        (tmp_path / "bin" / tool).symlink_to(shutil.which(tool) or tool)
    (tmp_path / "bin" / "ssh").write_text(f'#!/bin/sh\necho "$@" >> "$HOME/ssh-calls"\n{answer}\n')
    (tmp_path / "bin" / "ssh").chmod(0o755)
    path = {"PATH": str(tmp_path / "bin")}
    seeded = prepare(tmp_path / "seeded", {"config.yaml": config})
    run(["doctor"], seeded, False, path)
    (seeded / "u" / "ssh-calls").unlink(missing_ok=True)
    ours, theirs = tmp_path / "new", tmp_path / "old"
    shutil.copytree(seeded, ours, symlinks=True)
    shutil.copytree(seeded, theirs, symlinks=True)
    new = run(["doctor"], ours, True, path)
    old = run(["doctor"], theirs, False, path)
    mine = doctor_sections(new[0].replace(str(ours), "<ROOT>"))
    assert mine == doctor_sections(old[0].replace(str(theirs), "<ROOT>"))
    # The summary numbers every issue; the install's own (packages, tools) differ between the builds.
    rows = [[re.sub(r"^  \d+\. ", "  N. ", line) for line in out.splitlines() if "SSH" in line]
            for out in (new[0], old[0])]
    assert rows[0] == rows[1] and rows[0]
    calls = [(root / "u" / "ssh-calls").read_text() if (root / "u" / "ssh-calls").exists() else ""
             for root in (ours, theirs)]
    assert calls[0] == calls[1]


CONTAINER_HOMES = {
    "local": "",
    "ssh": "terminal:\n  backend: ssh\n  ssh_host: box.example.test\n",
    "docker": "terminal:\n  backend: docker\n",
}


@pytest.mark.parametrize("name", list(CONTAINER_HOMES))
def test_doctor_in_a_container_matches_main(name: str, tmp_path: Path) -> None:
    """Inside a container (here: KUBERNETES_SERVICE_HOST, which both builds read as one): any backend but docker
    is taken as local, with main's one-line explanation; an explicit docker backend is checked. A stand-in
    `docker` on PATH answers `version` (main's launcher would otherwise find the host's own)."""
    (tmp_path / "bin").mkdir()
    for tool in ("realpath", "dirname"):
        (tmp_path / "bin" / tool).symlink_to(shutil.which(tool) or tool)
    (tmp_path / "bin" / "docker").write_text("#!/bin/sh\nexit 0\n")
    (tmp_path / "bin" / "docker").chmod(0o755)
    path = {"PATH": str(tmp_path / "bin"), "KUBERNETES_SERVICE_HOST": "10.0.0.1"}
    seeded = prepare(tmp_path / "seeded", {"config.yaml": CONTAINER_HOMES[name]} if CONTAINER_HOMES[name] else {})
    run(["doctor"], seeded, False, path)
    ours, theirs = tmp_path / "new", tmp_path / "old"
    shutil.copytree(seeded, ours, symlinks=True)
    shutil.copytree(seeded, theirs, symlinks=True)
    new = run(["doctor"], ours, True, path)
    old = run(["doctor"], theirs, False, path)
    assert new[2] != 69, new[1]
    mine = doctor_sections(new[0].replace(str(ours), "<ROOT>"))
    assert mine == doctor_sections(old[0].replace(str(theirs), "<ROOT>"))
    rows = [[re.sub(r"^  \d+\. ", "  N. ", line) for line in out.replace(str(root), "<ROOT>").splitlines()
             if any(word in line for word in ("container", "Docker", "Podman", "SSH"))]
            for out, root in ((new[0], ours), (old[0], theirs))]
    assert rows[0] == rows[1], "\n".join((new[0].split("─" * 60)[-1], "----- main:", old[0].split("─" * 60)[-1]))


PACKAGED_INSTALLS = {   # the home's .install_method stamp; docker counts only inside a container; hermes on PATH
    "docker image": ("docker", {"KUBERNETES_SERVICE_HOST": "10.0.0.1"}, True),
    "docker image, no command": ("docker", {"KUBERNETES_SERVICE_HOST": "10.0.0.1"}, False),
    "termux apt": ("apt", {}, True),
    "docker stamp on the host": ("docker", {}, True),
}


@pytest.mark.parametrize("name", list(PACKAGED_INSTALLS))
def test_doctor_command_installation_of_a_packaged_install_matches_main(name: str, tmp_path: Path) -> None:
    """An install the packaging owns (the image, Termux's APT): main's "Hermes command managed by <method>" row
    (or its not-on-PATH warning and the method's own repair step) instead of the launcher and symlink rows."""
    method, extra, on_path = PACKAGED_INSTALLS[name]
    (tmp_path / "bin").mkdir()
    for tool in ("realpath", "dirname"):
        (tmp_path / "bin" / tool).symlink_to(shutil.which(tool) or tool)
    if on_path:
        (tmp_path / "bin" / "hermes").write_text("#!/bin/sh\nexit 0\n")
        (tmp_path / "bin" / "hermes").chmod(0o755)
    path = {"PATH": str(tmp_path / "bin"), **extra}
    seeded = prepare(tmp_path / "seeded", {".install_method": f"{method}\n"})
    run(["doctor"], seeded, False, path)
    ours, theirs = tmp_path / "new", tmp_path / "old"
    shutil.copytree(seeded, ours, symlinks=True)
    shutil.copytree(seeded, theirs, symlinks=True)
    new = run(["doctor"], ours, True, path)
    old = run(["doctor"], theirs, False, path)
    assert new[2] != 69, new[1]

    def install_rows(out: str, root: Path) -> list[str]:
        # The builds' own launchers live in different trees (outside the test's control); the per-package
        # "Repair <dist>" steps follow the venv's installed extras, which differ between the two venvs.
        text = re.sub(r"(Hermes entry point exists \().*?(\))", r"\1<BUILD>\2",
                      out.replace(str(root), "<ROOT>").replace(str(tmp_path), "<TMP>"))
        section = text.split("Command Installation", 1)[1].split("\n\n◆", 1)[0].split("\n◆", 1)[0]
        steps = [re.sub(r"^  \d+\. ", "  N. ", line) for line in text.splitlines()
                 if any(word in line for word in ("managed", "symlink", "recreate", "pkg upgrade", "on PATH"))
                 and not re.match(r"^  \d+\. Repair ", line)]
        return [*section.splitlines(), "--", *steps]

    assert install_rows(new[0], ours) == install_rows(old[0], theirs), new[0]


LIGHTPANDA = "browser:\n  engine: lightpanda\n"
LIGHTPANDA_HOMES = {   # (config.yaml, .env, a lightpanda on PATH)
    "found": (LIGHTPANDA, "", True),
    "missing": (LIGHTPANDA, "", False),
    "cdp url": (LIGHTPANDA + "  cdp_url: http://127.0.0.1:9/\n", "", True),
    "real profile": (LIGHTPANDA + "  use_real_profile: true\n", "", True),
    "browserbase": (LIGHTPANDA + "  cloud_provider: browserbase\n", "BROWSERBASE_API_KEY=bb-key\n", True),
    "browser use key": (LIGHTPANDA, "BROWSER_USE_API_KEY=bu-key\n", True),
    "written local": (LIGHTPANDA + "  cloud_provider: local\n", "BROWSER_USE_API_KEY=bu-key\n", False),
}


@pytest.mark.parametrize("name", list(LIGHTPANDA_HOMES))
def test_doctor_lightpanda_engine_matches_main(name: str, tmp_path: Path) -> None:
    """`browser.engine: lightpanda`: what shadows it (a CDP override, the real-profile consent, a cloud provider),
    else whether the binary is found, with main's words and hints. Chromium is pinned to a stand-in on both sides:
    main otherwise looks in its own runtime directory's pm store, which this test does not control."""
    config, dotenv, on_path = LIGHTPANDA_HOMES[name]
    (tmp_path / "chromium").write_text("#!/bin/sh\nexit 0\n")
    (tmp_path / "chromium").chmod(0o755)
    config = config.replace("browser:\n", f"browser:\n  executable_path: {tmp_path / 'chromium'}\n", 1)
    (tmp_path / "bin").mkdir()
    for tool in ("realpath", "dirname"):
        (tmp_path / "bin" / tool).symlink_to(shutil.which(tool) or tool)
    if on_path:
        (tmp_path / "bin" / "lightpanda").write_text("#!/bin/sh\nexit 0\n")
        (tmp_path / "bin" / "lightpanda").chmod(0o755)
    files = {"config.yaml": config, **({".env": dotenv} if dotenv else {})}
    seeded = prepare(tmp_path / "seeded", files)
    path = {"PATH": str(tmp_path / "bin")}
    run(["doctor"], seeded, False, path)
    ours, theirs = tmp_path / "new", tmp_path / "old"
    shutil.copytree(seeded, ours, symlinks=True)
    shutil.copytree(seeded, theirs, symlinks=True)
    new = run(["doctor"], ours, True, path)
    old = run(["doctor"], theirs, False, path)
    assert new[2] != 69, new[1]

    def rows(out: str) -> list[str]:
        lines = out.replace(str(tmp_path), "<TMP>").splitlines()
        return [line for i, line in enumerate(lines)
                if "ightpanda" in line or (i and "ightpanda" in lines[i - 1] and line.startswith("    →"))]

    assert rows(new[0]) == rows(old[0]), new[0]
    assert rows(old[0]), old[0]
    chromium = [[line for line in out.splitlines() if re.match(r"^ +[✓⚠✗→] Chromium", line)]
                for out in (new[0], old[0])]
    assert chromium[0] == chromium[1] == [f"  ✓ Chromium ({tmp_path / 'chromium'})"]


RESET_HOMES = {
    "idle at the top": "session_reset:\n  mode: idle\n  idle_minutes: 30\n",
    "daily under gateway": "gateway:\n  session_reset:\n    mode: daily\n    at_hour: 4\n",
    "both": "session_reset:\n  mode: both\n",
    "none mode": "session_reset:\n  mode: none\n",
    "plugin named, not installed": ("session_reset:\n  mode: idle\n"
                                    "plugins:\n  enabled:\n  - hermes-session-reset-policy\n"),
}


@pytest.mark.parametrize("name", list(RESET_HOMES))
def test_doctor_retired_session_reset_matches_main(name: str, tmp_path: Path) -> None:
    """The retired idle/daily policy: main's notice and step, and no "applied" claim for a plugin that is only
    named in plugins.enabled (main asks whether it is installed and on)."""
    seeded = prepare(tmp_path / "seeded", {"config.yaml": RESET_HOMES[name]})
    run(["doctor"], seeded, False)
    ours, theirs = tmp_path / "new", tmp_path / "old"
    shutil.copytree(seeded, ours, symlinks=True)
    shutil.copytree(seeded, theirs, symlinks=True)
    new = run(["doctor"], ours, True)
    old = run(["doctor"], theirs, False)
    assert new[2] != 69, new[1]

    def rows(out: str) -> list[str]:
        section = dict(doctor_sections(out)).get("Session Reset (timers removed Sep 7, 2026)")
        steps = [re.sub(r"^  \d+\. ", "  N. ", line) for line in out.splitlines() if "session_reset" in line
                 and re.match(r"^  \d+\. ", line)]
        return [*(section or ["<no section>"]), "--", *steps]

    assert rows(new[0]) == rows(old[0]), new[0]

"""Exercise the CLI and the real stdio MCP transport with a local, inert diagnostic driver."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hermes.core.config.store import ConfigStore
from hermes.tools import runtime

HERMES = str(Path(sys.executable).with_name("hermes"))
pytestmark = pytest.mark.skipif(os.name != "posix", reason="Uses a shebang executable as the synthetic driver.")

_DRIVER = '''
import json, os, sys
from pathlib import Path

here = Path(__file__).parent
mode = (here / "mode").read_text()
assert "OPENAI_API_KEY" not in os.environ
assert os.environ["CUA_DRIVER_RS_TELEMETRY_ENABLED"] == "0"
if sys.argv[1] == "manifest":
    requirements = {"mcp": ["--grant", "--socket"],
                    "serve": ["--socket", "--permission-mode", "--capability-manifest",
                              "--approve-capability-manifest", "--embedded"],
                    "stop": ["--socket"]}
    if mode == "missing":
        requirements["mcp"].remove("--grant")
    commands = [{"name": k, "args": [{"name": flag} for flag in flags]} for k, flags in requirements.items()]
    print(json.dumps({"binary_version": "0.19.0" if mode == "old" else "0.52.0",
                      "mcp_invocation": {"args": ["mcp"]}, "subcommands": commands}))
elif sys.argv[1] == "--version":
    print("cua-driver 0.52.0")
elif sys.argv[1] == "doctor":
    print(json.dumps({"ok": mode != "broken", "probes": [
        {"label": "fixture", "status": "ok", "message": "healthy"}]}))
elif sys.argv[1] == "mcp":
    for line in sys.stdin:
        req = json.loads(line)
        if "id" not in req:
            continue
        if req["method"] == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {}}
        elif req["method"] == "tools/list":
            result = {"tools": [{"name":"health_report"}]}
        else:
            assert req["method"] == "tools/call"
            assert req["params"]["name"] == "health_report"
            (here / "arguments").write_text(json.dumps(req["params"]["arguments"]))
            report = {"schema_version": 1, "overall":"ok", "driver_version":"0.51.0",
                      "checks":[{"name":"screen_capture_capability", "status":"pass",
                                 "data":{"display_count": 0 if mode == "headless" else 1}}]}
            if mode == "fallback":
                result = {"isError": True}
            elif mode == "legacy":
                result = {"content":[{"type":"text", "text":json.dumps(report)}]}
            else:
                result = {"structuredContent":report}
        print(json.dumps({"jsonrpc":"2.0", "id":req["id"], "result":result}), flush=True)
else:
    raise AssertionError(sys.argv)
'''


def _fixture(home: Path, mode: str = "ready") -> Path:
    driver = home / "fixture-driver"
    driver.write_text(f"#!{sys.executable}\n" + _DRIVER)
    driver.chmod(0o700)
    (home / "mode").write_text(mode)
    return driver


def _cli(home: Path, *args: str, mode: str = "ready") -> subprocess.CompletedProcess[str]:
    env = {"HOME": str(home), "HERMES_HOME": str(home), "PATH": os.environ["PATH"], "LANG": "C.UTF-8",
           "OPENAI_API_KEY": "fixture-private", "HERMES_DISABLE_LAZY_INSTALLS": "1"}
    env["HERMES_CUA_DRIVER_CMD"] = str(home / "not-there" if mode == "absent" else _fixture(home, mode))
    return subprocess.run([HERMES, *args], env=env, cwd=home, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=15, check=False)


@pytest.mark.parametrize("command", [
    ("computer-use", "status"), ("computer-use", "install", "--upgrade"), ("tools", "post-setup", "cua_driver"),
])
def test_runtime_contract_never_replaces_an_external_override(tmp_path: Path, command: tuple[str, ...]) -> None:
    for mode, code, message in (("ready", 0, "ready"), ("old", 1, "0.20.0 or newer"),
                                ("missing", 1, "mcp --grant"), ("absent", 1, "HERMES_CUA_DRIVER_CMD")):
        result = _cli(tmp_path, *command, mode=mode)
        assert result.returncode == code, result
        assert message in result.stdout + result.stderr
        assert not (tmp_path / "installs").exists()
        assert not (tmp_path / "tools").exists()


@pytest.mark.parametrize("mode", ["ready", "legacy", "headless", "fallback"])
def test_doctor_drives_health_report_and_recovers_legacy_payloads(tmp_path: Path, mode: str) -> None:
    result = _cli(tmp_path, "computer-use", "doctor", "--include", "tcc", "--include", "identity",
                  "--skip", "screenshot", "--json", mode=mode)
    assert result.returncode == (1 if mode == "headless" else 0), result
    report = json.loads(result.stdout)
    assert json.loads((tmp_path / "arguments").read_text()) == {"include": ["tcc", "identity"], "skip": ["screenshot"]}
    if mode == "fallback":
        assert report["fallback"] and report["checks"][0]["label"] == "fixture"
    else:
        assert report["hermes_identity"]["version_mismatch"] is True
        assert report["overall"] == ("degraded" if mode == "headless" else "ok")
    assert "fixture-private" not in result.stdout + result.stderr


@pytest.mark.skipif(sys.platform == "darwin", reason="macOS requires the separate TCC probe.")
def test_permissions_status_is_read_only(tmp_path: Path) -> None:
    for mode, ready in (("ready", True), ("broken", False), ("absent", None)):
        result = _cli(tmp_path, "computer-use", "permissions", "status", "--json", mode=mode)
        assert result.returncode == (0 if ready else 1), result
        report = json.loads(result.stdout)
        assert report["ready"] is ready and not report["can_grant"]
        assert report["installed"] is (mode != "absent")


def test_post_setup_uses_fixed_keys_and_respects_selected_binaries(tmp_path: Path) -> None:
    refused = _cli(tmp_path, "tools", "post-setup", "../other")
    assert refused.returncode == 2 and "Unknown post-setup key" in refused.stdout
    store = ConfigStore(tmp_path)
    store.set(("browser", "executable_path"), str(tmp_path / "fixture-driver"))
    result = _cli(tmp_path, "tools", "post-setup", "chromium")
    assert result.returncode == 0 and "Chromium ready:" in result.stdout
    store.set(("browser", "executable_path"), str(tmp_path / "missing"))
    result = _cli(tmp_path, "tools", "post-setup", "chromium")
    assert result.returncode == 1 and "browser.executable_path" in result.stdout
    store.set_secret("XAI_API_KEY", "fixture-xai")
    result = _cli(tmp_path, "tools", "post-setup", "xai_grok")
    assert result.returncode == 0 and "Credentials already configured" in result.stdout
    assert "fixture-xai" not in result.stdout + result.stderr
    result = _cli(tmp_path, "tools", "post-setup", "openai_codex")
    assert result.returncode == 0 and "hermes auth add openai-codex" in result.stdout
    assert not (tmp_path / "auth.json").exists()


def test_runtime_reads_main_store_and_profile_pm_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import pm

    store = tmp_path / "store"
    old = store / "cua" / "cua-driver"
    old.parent.mkdir(parents=True)
    old.write_text("old fixture")
    (store / "facts.json").write_text(json.dumps({"packages": {"cua-driver": {"entry": "cua"}}}))
    env = {"HOME": str(tmp_path), "HERMES_RUNTIME_DIR": str(store), "PATH": ""}
    assert runtime.cua_driver(tmp_path, env) == str(old)
    managed = _fixture(tmp_path)

    def find(layout: pm.Layout, name: str) -> pm.Tool:
        assert layout.home == tmp_path and layout.store == store and name == "cua-driver"
        return pm.Tool(name, "0.52.0", tmp_path, managed, {})

    monkeypatch.setattr(pm, "find_tool", find)
    assert runtime.cua_driver(tmp_path, env) == str(managed)


@pytest.mark.parametrize(("command", "available"), [("", False), ("cua-driver", True), ("~/bin/cua-driver", True)])
def test_computer_use_ignores_an_unselected_driver_on_path(
        tmp_path: Path, command: str, available: bool) -> None:
    from hermes.core.config.store import Config
    from hermes.tools.registry.types import SurfaceContext
    from hermes.tools.specs.computer_use import computer_use_available

    binary = tmp_path / "bin" / "cua-driver"
    binary.parent.mkdir()
    binary.write_text("#!/bin/sh\nexit 1\n")
    binary.chmod(0o700)
    env = {"HOME": str(tmp_path), "HERMES_HOME": str(tmp_path / "profile"), "PATH": str(binary.parent),
           "HERMES_RUNTIME_DIR": str(tmp_path / "store"), "HERMES_CUA_DRIVER_CMD": command}
    surface = SurfaceContext("cli", "m", "custom", False, Config({}), env)
    assert computer_use_available(surface) is available
    assert runtime.cua_driver(tmp_path / "profile", env) == (str(binary) if available else None)
    assert not (tmp_path / "store").exists()

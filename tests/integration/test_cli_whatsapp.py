"""Offline messaging setup in private profiles, exercised through the actual parser."""

import os
import subprocess
import sys
from pathlib import Path

from hermes.core.config.store import ConfigStore

_PHONE = "123456789876543"
_TOKEN = "EAA" + "w" * 110
_SECRET = "ac" * 16


def _run(root: Path, command: str, *lines: str, code: int = 0) -> str:
    process = subprocess.run(
        [sys.executable, "-I", "-m", "hermes.cli", command],
        input="\n".join(lines) + "\n", text=True, capture_output=True, timeout=10, cwd=root,
        env={**os.environ, "HOME": str(root), "HERMES_HOME": str(root)},
    )
    assert process.returncode == code, (process.stdout, process.stderr)
    return process.stdout + process.stderr


def test_whatsapp_business_validates_and_preserves_existing_settings(tmp_path: Path) -> None:
    output = _run(tmp_path, "whatsapp-cloud", "", "15550101010", _PHONE, "short", _TOKEN, _SECRET,
                  "98765432123456", "12345678901", "+1 555-010-1010,+1 555-010-1010,555")
    assert "Phone Number ID" in output and "complete Meta token" in output
    assert _TOKEN not in output and _SECRET not in output
    store = ConfigStore(tmp_path)
    values = store.env().raw
    verify = values["WHATSAPP_CLOUD_VERIFY_TOKEN"]
    assert verify in output and len(verify) > 30
    assert values["WHATSAPP_CLOUD_ALLOWED_USERS"] == "15550101010,555"
    assert values["WHATSAPP_CLOUD_PHONE_NUMBER_ID"] == _PHONE
    assert values["WHATSAPP_CLOUD_ACCESS_TOKEN"] == _TOKEN
    assert values["WHATSAPP_CLOUD_WABA_ID"] == "12345678901"
    assert values["WHATSAPP_CLOUD_APP_SECRET"] == _SECRET
    again = _run(tmp_path, "whatsapp-cloud", "", "", "", "", "", "", "n", "")
    assert verify not in again and _TOKEN not in again and _SECRET not in again
    assert store.env().raw == values
    _run(tmp_path, "whatsapp-cloud", "", "", "", "", "", "", "y", "*")
    assert store.env().raw["WHATSAPP_CLOUD_VERIFY_TOKEN"] != verify
    assert store.env().raw["WHATSAPP_CLOUD_ALLOWED_USERS"] == "*"


def test_aborted_cloud_setup_does_not_leave_half_a_configuration(tmp_path: Path) -> None:
    _run(tmp_path, "whatsapp-cloud", "", _PHONE, "", code=1)
    assert "WHATSAPP_CLOUD_PHONE_NUMBER_ID" not in ConfigStore(tmp_path).env().raw


def test_whatsapp_refuses_a_pipe(tmp_path: Path) -> None:
    assert "interactive terminal" in _run(tmp_path, "whatsapp", "1", "*", code=1)
    assert not ConfigStore(tmp_path).env().get("WHATSAPP_ENABLED")


def _pair(root: Path, answers: str, code: int = 0) -> str:
    import pty

    master, slave = pty.openpty()
    try:
        command = [sys.executable, "-I", "-m", "hermes.cli", "whatsapp", "--passkey-browser", "fixture browser"]
        process = subprocess.Popen(command, cwd=root, stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, env={**os.environ, "HOME": str(root), "HERMES_HOME": str(root)})
        try:
            os.write(master, answers.encode())
            out, err = process.communicate(timeout=10)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        assert process.returncode == code, (err, out)
        return out + err
    finally:
        os.close(master)
        os.close(slave)


def test_whatsapp_pairs_privately_and_a_failed_repair_keeps_the_old_session(tmp_path: Path) -> None:
    import shutil

    if os.name != "posix" or shutil.which("node") is None:
        import pytest

        pytest.skip("Needs a terminal and Node to run the fixture bridge.")
    store = ConfigStore(tmp_path)
    store.set_secret("PRIVATE_TEST_KEY", "do-not-inherit")
    script = tmp_path / "test-pair.mjs"
    source = """
import fs from 'node:fs'
const args = process.argv.slice(2)
if (!args.includes('--pair-only') || args[args.indexOf('--passkey-browser')+1] !== 'fixture browser') process.exit(2)
if (process.env.PRIVATE_TEST_KEY || process.env.WHATSAPP_WEB_VERSION !== '2.3000.12345') process.exit(3)
const folder = args[args.indexOf('--session')+1]
fs.writeFileSync(folder+'/creds.json', JSON.stringify({me:{id:'test-user'}}))
"""
    store.set(("gateway", "platforms", "whatsapp", "bridge_script"), str(script))
    store.set(("gateway", "platforms", "whatsapp", "web_version"), [2, 3000, 12345])
    # Exit 0 can also be a user closing the QR before the bridge has a validated identity.
    script.write_text("process.exit(0)")
    assert "did not finish" in _pair(tmp_path, "1\n1234, 5678\n", code=1)
    assert not store.env().get("WHATSAPP_ENABLED")
    assert not store.env().get("WHATSAPP_MODE")
    script.write_text(source)
    assert "paired" in _pair(tmp_path, "1\n1234, 5678\n")
    creds = tmp_path / "platforms" / "whatsapp" / "session" / "creds.json"
    assert "test-user" in creds.read_text()
    assert creds.stat().st_mode & 0o077 == 0
    assert store.env().get("WHATSAPP_MODE") == "bot"
    assert store.env().get("WHATSAPP_ENABLED") == "true"
    assert store.env().get("WHATSAPP_ALLOWED_USERS") == "1234,5678"
    script.write_text("process.exit(1)")
    assert "did not finish" in _pair(tmp_path, "n\ny\n", code=1)
    assert "test-user" in creds.read_text()
    store.delete_secret("WHATSAPP_ENABLED")
    assert "paired" in _pair(tmp_path, "n\nn\n")
    assert store.env().get("WHATSAPP_ENABLED") == "true"
    store.set(("gateway", "platforms", "whatsapp", "web_version"), "2.invalid")
    assert "web_version" in _pair(tmp_path, "n\n", code=1)
    assert "test-user" in creds.read_text()

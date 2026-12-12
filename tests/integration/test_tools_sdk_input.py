"""Remote SDK file uploads deliver bytes on stdin without exposing them in a command."""

import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from hermes.core.config.store import Config
from hermes.tools import SurfaceContext
from hermes.tools.exec.backends import BackendError
from hermes.tools.exec.backends.daytona import Daytona
from hermes.tools.exec.backends.vercel import Vercel
from hermes.tools.specs.code_execution import sandbox_available

pytestmark = pytest.mark.platforms("posix")


class Sandbox:
    def __init__(self, root: Path, fail: bool = False) -> None:
        self.root = root
        self.fail = fail
        self.process = self.fs = self
        self.commands: list[str] = []

    def _mapped(self, text: str) -> str:
        return text.replace("/tmp/hermes-stdin-", str(self.root / "input-"))

    def _run(self, command: list[str]) -> SimpleNamespace:
        self.commands.extend(command)
        proc = subprocess.run([self._mapped(word) for word in command], cwd=self.root, env={"PATH": os.environ["PATH"]},
                              capture_output=True, timeout=10, check=False)
        return SimpleNamespace(result=proc.stdout.decode(), output=proc.stdout, exit_code=proc.returncode)

    def exec(self, command: str, timeout: int) -> SimpleNamespace:
        return self._run(["bash", "-c", command])

    def run_command(self, name: str, words: list[str], cwd: str) -> SimpleNamespace:
        return self._run([name, *words])

    def upload_file(self, data: bytes, path: str) -> None:
        dest = Path(self._mapped(path))
        assert dest.parent.stat().st_mode & 0o777 == 0o700
        dest.write_bytes(data)
        if self.fail:
            raise OSError("upload failed")

    def write_files(self, rows: list[dict]) -> None:
        assert rows[0]["mode"] == 0o600
        self.upload_file(rows[0]["content"], rows[0]["path"])


@pytest.mark.parametrize("provider", ["vercel", "daytona"])
@pytest.mark.parametrize("fail", [False, True])
def test_sdk_command_input_and_cleanup(tmp_path: Path, provider: str, fail: bool) -> None:
    sandbox = Sandbox(tmp_path, fail)
    backend = Vercel(sandbox, str(tmp_path), None) if provider == "vercel" else Daytona(sandbox, False, str(tmp_path))
    data = b"private bytes $HOME '$(exit 1)'\x00\n"
    if fail:
        with pytest.raises(BackendError, match="upload failed"):
            backend.run("cat", cwd="/", timeout=5, stop=lambda: False, stdin=data)
    else:
        done = backend.run("cat", cwd="/", timeout=5, stop=lambda: False, stdin=data)
        assert done.returncode == 0 and done.output == data
    assert "private bytes" not in str(sandbox.commands) and not list(tmp_path.iterdir())


def test_vercel_code_execution_follows_terminal_requirements() -> None:
    env = {"TERMINAL_ENV": "vercel_sandbox"}
    assert not sandbox_available(SurfaceContext("cli", "m", "custom", False, Config({}), env))
    env["VERCEL_OIDC_TOKEN"] = "synthetic"
    assert sandbox_available(SurfaceContext("cli", "m", "custom", False, Config({}), env))
    env["TERMINAL_VERCEL_RUNTIME"] = "node18"
    assert not sandbox_available(SurfaceContext("cli", "m", "custom", False, Config({}), env))

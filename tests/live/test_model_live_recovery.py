"""Live confirmations of recovery against OpenRouter with the operator's key (opt-in).

Run with `HERMES_LIVE=1` (and `HERMES_MAIN` to also run `main` on the same input); skipped without it
or without the key file. The stand-in (`tests/e2e/failing_provider.py`) is the judge for recovery;
these check that the shapes it scripts are the ones the real provider sends, at no cost:

- a model id OpenRouter does not know: a 400 "is not a valid model ID", classified `model_not_found`,
  answered at once with `main`'s words (no retries, no fallback configured);
- the same id with a free model as the fallback: the switch happens at once and the free model answers;
- a key OpenRouter does not know: a 401 "User not found.", the API-key words at once (the operator's key
  is not sent in this one).

Key rules (COMMON.md): the key is read from its file into the environment of the one process that needs
it, never printed, logged or written; the test home is deleted afterwards.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

KEY_FILE = Path("/home/dev/workspaces/_refs/secrets/openrouter.env")
pytestmark = pytest.mark.skipif(os.environ.get("HERMES_LIVE") != "1" or not KEY_FILE.is_file(),
                                reason="live OpenRouter checks run only with HERMES_LIVE=1 and the key file")
MISSING = "openai/gpt-retired-model-that-does-not-exist"
FREE = "nvidia/nemotron-3.5-lightning:free"


def _key() -> str:
    line = KEY_FILE.read_text().strip()
    return line.split("=", 1)[1].strip()


def _main_argv() -> list[str] | None:
    checkout = os.environ.get("HERMES_MAIN")
    if not checkout:
        return None
    sys.path.insert(0, str(Path(__file__).parents[1] / "differential"))
    from main_tree import hermes

    return [str(hermes())]


@contextmanager
def _home(config: str) -> Iterator[Path]:
    root = Path(tempfile.mkdtemp(prefix="live-recovery-", dir=os.environ.get("TMPDIR")))
    try:
        (root / "home").mkdir()
        (root / "work").mkdir()
        (root / "home" / "config.yaml").write_text(config)
        yield root
    finally:
        _stop_gateways(root / "home")
        shutil.rmtree(root, ignore_errors=True)  # nothing of the run is kept, logs included


def _stop_gateways(home: Path) -> None:
    marker = f"HERMES_HOME={home}".encode() + b"\0"
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if marker in Path(f"/proc/{pid}/environ").read_bytes():
                os.kill(int(pid), signal.SIGTERM)
        except OSError:
            continue


def _run(side: str, root: Path, key: str) -> tuple[int, str]:
    environ = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")}
    environ.update(HERMES_HOME=str(root / "home"), HOME=str(root), TZ="UTC", NO_COLOR="1", TERM="dumb",
                   HERMES_NO_UPDATE_CHECK="1", OPENROUTER_API_KEY=key)
    if side == "main":
        sys.path.insert(0, str(Path(__file__).parents[1] / "differential"))
        from main_tree import environment

        environ.update({k: v for k, v in environment().items() if k != "HERMES_HOME"})
        argv = _main_argv()
        assert argv is not None
    else:
        environ.pop("PYTHONPATH", None)
        argv = [str(Path(sys.executable).parent / "hermes")]
    done = subprocess.run([*argv, "-z", "Reply with the single word: ok"], env=environ, cwd=root / "work",
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300, check=False)
    return done.returncode, done.stdout.strip()


def _sides() -> list[str]:
    return ["ours", "main"] if _main_argv() else ["ours"]


def test_an_unknown_model_id_ends_the_turn_at_once_in_mains_words() -> None:
    config = f"model:\n  provider: openrouter\n  default: {MISSING}\n"
    for side in _sides():
        with _home(config) as root:
            code, out = _run(side, root, _key())
        assert code == 2, (side, out)
        assert out.startswith(f"Model '{MISSING}' isn't available on OpenRouter. Pick a different model"), (side, out)
        assert f"Provider said: HTTP 400: {MISSING} is not a valid model ID" in out, (side, out)


def test_an_unknown_model_id_falls_back_to_the_free_model_at_once() -> None:
    config = (f"model:\n  provider: openrouter\n  default: {MISSING}\n"
              f"fallback_providers:\n  - provider: openrouter\n    model: {FREE}\n")
    for side in _sides():
        with _home(config) as root:
            code, out = _run(side, root, _key())
        assert code == 0, (side, out)
        assert out and "isn't available" not in out, (side, out)


def test_a_key_openrouter_does_not_know_gets_the_api_key_words() -> None:
    config = f"model:\n  provider: openrouter\n  default: {FREE}\n"
    for side in _sides():
        with _home(config) as root:
            code, out = _run(side, root, "sk-or-v1-" + "0" * 64)
        assert code == 2, (side, out)
        assert out.startswith("OpenRouter rejected your API key, so the model can't be reached."), (side, out)
        assert "Provider said: HTTP 401: User not found." in out, (side, out)

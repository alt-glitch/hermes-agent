"""Start-up: what a host pays before a conversation's first reply.

The rpc lead measured `import hermes.agent` grown from 57 ms to about 150 ms after round 2 (checkpoints,
the background review, delegation, the compaction engine all loaded with the package). The package roots
now resolve their names on first use and the session loads each of those when it is first needed:
checkpoints when they are on (off by default) or asked about, the review's fork when a review is due,
delegation at the first `delegate_task` or background result, the compaction engine when a compaction
runs. This checks the modules a fresh interpreter holds after each import, which a loaded machine cannot
move, rather than timing it.
"""
from __future__ import annotations

import importlib
import json
import subprocess
import sys

import pytest

# Loaded by a session only when the feature is used.
DEFERRED = (
    "hermes.agent.checkpoints.store", "hermes.agent.checkpoints.maintenance", "hermes.agent.checkpoints._git",
    "hermes.agent.review.fork", "hermes.agent.delegation.calls", "hermes.agent.delegation.child",
    "hermes.agent.delegation.control", "hermes.agent.compaction._compact", "hermes.agent.compaction._assemble",
    "hermes.agent.compaction._summary", "hermes.agent.oneshot",
)


def _loaded_after(statement: str) -> set[str]:
    probe = f"import sys, json\n{statement}\nprint(json.dumps(sorted(sys.modules)))"
    out = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=60)
    return set(json.loads(out.stdout))


def test_the_package_root_loads_nothing_until_a_name_is_used() -> None:
    loaded = _loaded_after("import hermes.agent")
    assert not {m for m in loaded if m.startswith(("hermes.agent.", "hermes.model"))}


@pytest.mark.parametrize("statement", [
    "from hermes.agent import Session, SessionOptions, TurnResult",
    "import hermes.agent.session",
])
def test_a_session_does_not_load_what_only_a_used_feature_needs(statement: str) -> None:
    assert not _loaded_after(statement) & set(DEFERRED), statement


def test_the_checkpoints_commands_do_not_load_the_conversation_loop() -> None:
    loaded = _loaded_after("from hermes.agent.checkpoints import status, prune, CheckpointPolicy")
    assert "hermes.agent.session" not in loaded and "hermes.agent._turn" not in loaded


@pytest.mark.parametrize("package", ["hermes.agent", "hermes.agent.checkpoints", "hermes.agent.compaction",
                                     "hermes.agent.review"])
def test_every_root_name_still_resolves(package: str) -> None:
    module = importlib.import_module(package)
    for name in module.__all__:
        assert getattr(module, name) is not None, f"{package}.{name}"

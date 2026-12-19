"""`hermes webhook remove`: one route goes under the subscriptions lock, the others and the file's mode stay,
`main`'s words for a name that is not there; with the webhook platform off, the setup hint and exit 1.
(Compared with `main` by hand on the same home: same output and the same bytes, `_refs/tmp/services/r2b/`.)"""

import json
import os
import subprocess
from pathlib import Path

HERMES = Path(__file__).resolve().parents[2] / ".venv" / "bin" / "hermes"
ROUTES = {"gh": {"events": ["push"], "secret": "s3cr3t", "deliver": "log"}, "other": {"deliver": "log"}}


def _run(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "WEBHOOK_"))}
    env.update(HERMES_HOME=str(home), HOME=str(home / "user"))
    return subprocess.run(
        [str(HERMES), "webhook", *args], env=env, capture_output=True, text=True, timeout=60, check=False
    )


def test_remove_drops_one_route_and_keeps_the_rest(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("platforms:\n  webhook:\n    enabled: true\n")
    (tmp_path / "webhook_subscriptions.json").write_text(json.dumps(ROUTES, indent=2))
    done = _run(tmp_path, "remove", "GH")
    assert (done.returncode, done.stdout) == (0, "  Removed webhook subscription: gh\n")
    path = tmp_path / "webhook_subscriptions.json"
    assert path.read_text() == json.dumps({"other": {"deliver": "log"}}, indent=2)
    assert path.stat().st_mode & 0o777 == 0o600
    missing = _run(tmp_path, "rm", "nope")
    assert (missing.returncode, missing.stdout) == (
        0,
        "  No subscription named 'nope'.\n  Note: Static routes from config.yaml cannot be removed here.\n",
    )


def test_remove_with_the_platform_off_says_how_to_turn_it_on(tmp_path: Path) -> None:
    (tmp_path / "webhook_subscriptions.json").write_text(json.dumps(ROUTES))
    done = _run(tmp_path, "remove", "gh")
    assert done.returncode == 1 and "Webhook platform is not enabled" in done.stdout
    assert json.loads((tmp_path / "webhook_subscriptions.json").read_text()) == ROUTES


def test_stale_publish_cannot_undo_removal_or_restore_a_disabled_route(tmp_path: Path) -> None:
    import pytest

    from hermes.store import webhook_routes as webhooks

    path = tmp_path / webhooks.FILE
    path.write_text(json.dumps(ROUTES))
    snapshot = webhooks.read(tmp_path)
    for replacement in ({"other": {}}, {**ROUTES, "gh": {"enabled": False}}):
        original = json.dumps(replacement)
        path.write_text(original)
        with pytest.raises(webhooks.SubscriptionConflict):
            webhooks.replace(tmp_path, "gh", {"prompt": "stale"}, snapshot)
        assert path.read_text() == original


def test_bad_file_survives_failed_subscribe_and_remove(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("platforms: {webhook: {enabled: true}}\n")
    path = tmp_path / "webhook_subscriptions.json"
    path.write_text('{"gh": {"secret": "example')
    for action in ("subscribe", "remove"):
        done = _run(tmp_path, action, "gh")
        assert done.returncode == 1 and "Error:" in done.stdout
        assert path.read_text() == '{"gh": {"secret": "example'

"""A session the rewrite stores opens in `main`: `main`'s `sessions list --all` shows it, and
`main`'s `chat --resume ID -q` continues it, sending the stored rows as its history."""

import json
import os
from pathlib import Path

from tests.differential.baseline import requires_baseline, run_baseline
from tests.e2e import fake_provider
from tests.integration.waiting import until

from hermes.agent import Session, SessionOptions
from hermes.core.home import Home

MAIN_RESUME = (
    "import json, subprocess, sys; args = json.load(sys.stdin)\n"
    "def hermes(*argv):\n"
    "    p = subprocess.run([sys.executable, '-m', 'hermes_cli.main', *argv], capture_output=True, text=True,"
    " timeout=300, stdin=subprocess.DEVNULL)\n"
    "    return p.stdout, f'exit {p.returncode}: {p.stderr[-2000:]}'\n"
    "(listed, _), (resumed, why) = hermes('sessions', 'list', '--all'), hermes('chat', '--resume', args['id'], '-q',"
    " 'And again?')\n"
    "print(json.dumps({'list': listed, 'resume': resumed, 'resume_stderr': why}))")


@requires_baseline
def test_main_lists_and_resumes_our_session(tmp_path: Path) -> None:
    home_dir, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home_dir.mkdir()
    work.mkdir()
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "printf hi"}}]}, {"text": "First."},
             {"text": "Resumed fine."}]
    server = fake_provider.serve(steps, log)
    try:
        (home_dir / "config.yaml").write_text(
            "gateway:\n  unmanaged_idle_exit_seconds: 1\n"
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        (home_dir / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home_dir)}
        with Session.open(Home.at(home_dir), environ=environ, cwd=work, options=SessionOptions(source="cli")) as ours:
            assert ours.run_turn("Run it.").text == "First."
            ours_id, ours_last = ours.id, list(ours.transcript.wire())
        seen = run_baseline(MAIN_RESUME, {"id": ours_id}, home=str(home_dir))
        bodies = [b for line in log.read_text().split("\n") if line and (b := json.loads(line)["body"]).get("tools")]
    finally:
        server.shutdown()
        server.server_close()
        # Main's chat command leaves a gateway serving this home. Let it release its
        # files before pytest retires the home, including on a comparison failure.
        state = home_dir / "gateway_state.json"

        def stopped() -> bool:
            try:
                return json.loads(state.read_text()).get("gateway_state") == "stopped"
            except FileNotFoundError:
                return True

        until(stopped, timeout=30, interval=0.1,
              why="Main's session gateway did not exit after the client disconnected")
    assert ours_id in seen["list"]
    assert "Resumed fine." in seen["resume"], seen["resume_stderr"]
    history = [{k: m.get(k) for k in ("role", "content")} for m in bodies[-1]["messages"][1:-1]]
    assert history == [{k: m.get(k) for k in ("role", "content")} for m in ours_last[1:]]

"""Google Vertex AI with a service account (`main`'s `agent/vertex_adapter.py`): the real `hermes chat -q` with
`model.provider: vertex`, Google's token endpoint and `aiplatform.googleapis.com` played by `vertex_standin` behind
an HTTPS proxy, the model by `tests/e2e/fake_provider.py`.

What a user observes: the key file is exchanged for an OAuth2 token (a JWT grant for the cloud-platform scope),
which is sent as the Bearer on every call of the turn without a second exchange; the call goes to the project's
and region's OpenAI-compatible endpoint (`VERTEX_PROJECT_ID` over the key's own project, `vertex.region`); with no
credentials the turn fails with `main`'s guidance instead of sending a key file's path as a key.
"""

import importlib.util
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from vertex_standin import EMAIL, StandIn

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("fake_provider_vertex", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
HERMES = str(Path(sys.executable).parent / "hermes")
pytestmark = pytest.mark.platforms("posix")
MODEL = "google/gemini-3.6-flash"


@pytest.fixture
def google(tmp_path: Path) -> Iterator[tuple[StandIn, Path]]:
    server = fake_provider.serve([
        {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo vertex"}}]},
        {"text": "answered through Vertex"},
    ], tmp_path / "requests.jsonl")
    standin = StandIn(server.server_address[1])
    try:
        yield standin, tmp_path
    finally:
        standin.close()
        server.shutdown()
        server.server_close()


def _chat(home: Path, tmp: Path, standin: StandIn, env: dict[str, str],
          config: str = "") -> subprocess.CompletedProcess[str]:
    home.mkdir(exist_ok=True)
    (home / "config.yaml").write_text(f"model:\n  provider: vertex\n  default: {MODEL}\n{config}")
    (home / ".env").write_text("".join(f"{k}={v}\n" for k, v in env.items()))
    run_env = {k: v for k, v in os.environ.items()
               if not k.startswith(("HERMES_", "VERTEX_", "GOOGLE_", "HTTPS_PROXY", "https_proxy", "NO_PROXY"))}
    run_env |= {"HERMES_HOME": str(home), "HOME": str(tmp), "TZ": "UTC", "NO_GCE_CHECK": "True", **standin.env()}
    return subprocess.run([HERMES, "chat", "-q", "run it"], env=run_env, cwd=tmp, capture_output=True, text=True,
                          timeout=120)


def test_a_service_account_turn_sends_one_minted_token_to_the_projects_regional_endpoint(google) -> None:
    standin, tmp = google
    key = standin.service_account(tmp)
    done = _chat(tmp / "home", tmp, standin, {"VERTEX_CREDENTIALS_PATH": str(key), "VERTEX_PROJECT_ID": "billing-proj"},
                 "vertex:\n  region: us-central1\n  project_id: config-proj\n")
    assert "answered through Vertex" in done.stdout, done.stdout + done.stderr
    assert len(standin.grants) == 1   # both model calls of the turn reuse the token
    grant, claims = standin.grants[0], standin.claims()
    assert grant["grant_type"] == "urn:ietf:params:oauth:grant-type:jwt-bearer"
    assert (claims["iss"], claims["scope"], claims["aud"]) == (
        EMAIL, "https://www.googleapis.com/auth/cloud-platform", "https://oauth2.googleapis.com/token")
    path = "/v1beta1/projects/billing-proj/locations/us-central1/endpoints/openapi/chat/completions"
    assert [(host, p) for host, p, _ in standin.calls] == [("us-central1-aiplatform.googleapis.com", path)] * 2
    assert {headers["authorization"] for _, _, headers in standin.calls} == {f"Bearer {standin.tokens[0]}"}


def test_the_keys_own_project_and_the_global_host_by_default(google) -> None:
    standin, tmp = google
    key = standin.service_account(tmp, project="key-proj")
    done = _chat(tmp / "home", tmp, standin, {"GOOGLE_APPLICATION_CREDENTIALS": str(key)})
    assert "answered through Vertex" in done.stdout, done.stdout + done.stderr
    assert {(host, p) for host, p, _ in standin.calls} == {
        ("aiplatform.googleapis.com", "/v1beta1/projects/key-proj/locations/global/endpoints/openapi/chat/completions")}


def test_without_credentials_the_turn_says_how_to_provide_them(google) -> None:
    standin, tmp = google
    done = _chat(tmp / "home", tmp, standin, {"GOOGLE_APPLICATION_CREDENTIALS": str(tmp / "missing.json")})
    assert "Vertex AI credentials could not be resolved. Vertex uses OAuth2 (not a static API key)" in (
        done.stdout + done.stderr)
    assert not standin.calls and not standin.grants

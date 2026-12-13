"""`hermes skills publish --to github`, differential: a recording stand-in answers for api.github.com; `main`'s
publish runs against it (its HTTP moved there by host) and so does this tree's (in-process, the host moved by
`Endpoints`; the command's own checks before it are in tests/e2e/test_skills_publish.py). Both must send the
same requests (method, path, JSON body; the upload order is the file system's in `main`, so the requests are
compared as a sorted list) and report the same outcome: the pull request's URL, a refused fork, or GitHub's
answer to a failed pull request.
"""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv
from tests.integration.standin_http import Recorded, Reply, StandIn

from hermes.tools.knowledge.skills import publish
from hermes.tools.net import Endpoints, Http, UrlPolicy

pytestmark = [pytest.mark.platforms("linux"), requires_main]
API = "/api.github.com/repos"

DRIVER = r"""
import json, os, sys
from urllib.parse import urlsplit
STAND = os.environ["STANDIN"]
import httpx
_sync = httpx.HTTPTransport.handle_request
def sync(self, request):
    p = urlsplit(str(request.url))
    if p.netloc == "api.github.com":
        request.url = httpx.URL(f"{STAND}/{p.netloc}{p.path}" + (f"?{p.query}" if p.query else ""))
        request.headers["Host"] = request.url.netloc.decode()
    return _sync(self, request)
httpx.HTTPTransport.handle_request = sync
from hermes_cli.skills_hub import _github_publish
from tools.skills_hub_github import GitHubAuth
case = json.load(sys.stdin)
ok, message = _github_publish(__import__("pathlib").Path(case["skill"]), case["name"], case["repo"], GitHubAuth())
print(json.dumps([ok, message]))
"""


def _routes(case: str) -> dict[str, Any]:
    pulls = (Reply({"message": "Validation Failed"}, 422) if case == "pr-refused"
             else Reply({"html_url": "https://github.com/acme/skills/pull/7"}, 201))
    return {
        f"POST {API}/acme/skills/forks": (Reply({}, 403) if case == "no-fork"
                                          else Reply({"full_name": "me/skills"}, 202)),
        f"GET {API}/acme/skills": Reply({"default_branch": "trunk"}),
        f"GET {API}/me/skills/git/refs/heads/trunk": Reply({"object": {"sha": "abc123"}}),
        f"POST {API}/me/skills/git/refs": Reply({"message": "Reference already exists"}, 422),
        f"POST {API}/acme/skills/pulls": pulls,
    }


def _upload(request: Recorded) -> Reply | None:
    return Reply({"content": {}}, 201) if request.method == "PUT" and "/contents/skills/" in request.path else None


@pytest.fixture
def skill(tmp_path: Path) -> Path:
    folder = tmp_path / "demo"
    (folder / "references").mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: demo\ndescription: A demo skill\n---\n\n# Demo\n")
    (folder / "references" / "notes.md").write_text("Notes.\n")
    (folder / "logo.bin").write_bytes(b"\x00\x01\xff")
    return folder


def _requests(stand: StandIn) -> list[tuple[str, str, Any]]:
    return sorted((r.method, r.path, r.json()) for r in stand.requests)


@pytest.mark.parametrize("case", ["published", "no-fork", "pr-refused"])
def test_publish_sends_mains_requests_and_reports_mains_outcome(skill: Path, tmp_path: Path, case: str) -> None:
    seen = {}
    with StandIn(_routes(case), fallback=_upload) as stand:
        env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "BENCH_HOME": str(tmp_path / "main-home"),
               "BENCH_CWD": str(tmp_path), "STANDIN": stand.url, "GITHUB_TOKEN": "ghp_test",
               "HERMES_ALLOW_PRIVATE_URLS": "1"}
        (tmp_path / "main-home").mkdir()
        done = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", DRIVER],
                              input=json.dumps({"skill": str(skill), "name": "demo", "repo": "acme/skills"}),
                              capture_output=True, text=True, env=env, timeout=300, check=False)
        assert done.returncode == 0, done.stderr[-3000:]
        seen["main"] = (json.loads(done.stdout.strip().splitlines()[-1]), _requests(stand))
        stand.requests.clear()
        http = Http({}, policy=UrlPolicy(allow_private=True))
        ours = publish.github(skill, "demo", "acme/skills", "ghp_test", http,
                              Endpoints(stand.rebase(["https://api.github.com"])))
        seen["ours"] = (list(ours), _requests(stand))
    (ok, _message), requests = seen["main"]
    assert ok is (case == "published")
    assert len(requests) == {"published": 8, "no-fork": 1, "pr-refused": 8}[case]
    assert seen["ours"] == seen["main"]

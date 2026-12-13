"""ClawHub, LobeHub and browse.sh skills, differential: one recording stand-in answers for clawhub.ai,
chat-agents.lobehub.com, browse.sh and raw.githubusercontent.com; `main`'s own source adapters fetch through it
(its HTTP moved there by host, paths kept) and so does this tree (`Endpoints`). Each case compares the recorded
identifier, the skill's name, its source, its files byte for byte and the lock metadata.

Cases from `main`'s adapters and fixes: a ClawHub slug two owners claim (`@owner/slug` asks `?owner=`, #104117),
an owner-less slug whose payload names the owner, a version only the versions list gives, an archive with an
unsafe member and a binary (both skipped), a version whose archive is unusable so its inline files are used;
a LobeHub agent turned into `main`'s SKILL.md (tags, title, system role) and one with no system role; a browse.sh
skill whose SKILL.md comes from the detail's `skillMdUrl`, and one from a raw.githubusercontent.com `sourceUrl`.
"""

import io
import json
import subprocess
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from main_tree import launcher, requires_main, venv
from tests.integration.standin_http import Recorded, Reply, StandIn

from hermes.tools.knowledge.skills import hub_sources
from hermes.tools.net import Endpoints, UrlPolicy

pytestmark = [pytest.mark.platforms("linux"), requires_main]
HOSTS = ("clawhub.ai", "chat-agents.lobehub.com", "browse.sh", "raw.githubusercontent.com")
SKILL = "---\nname: {name}\ndescription: {name} does things\n---\n\n# {name}\n\nSteps.\n"

DRIVER = r"""
import json, os, sys
from urllib.parse import urlsplit
STAND, HOSTS = os.environ["STANDIN"], set(os.environ["STANDIN_HOSTS"].split(","))
import httpx
_sync = httpx.HTTPTransport.handle_request
def sync(self, request):
    p = urlsplit(str(request.url))
    if p.netloc in HOSTS:
        request.url = httpx.URL(f"{STAND}/{p.netloc}{p.path}" + (f"?{p.query}" if p.query else ""))
        request.headers["Host"] = request.url.netloc.decode()
    return _sync(self, request)
httpx.HTTPTransport.handle_request = sync
from tools.skills_hub_clawhub import ClawHubSource
from tools.skills_hub_sources import BrowseShSource, LobeHubSource
case = json.load(sys.stdin)
source = {"clawhub": ClawHubSource, "lobehub": LobeHubSource, "browse-sh": BrowseShSource}[case["registry"]]()
bundle = source.fetch(case["identifier"])
if bundle is None:
    print(json.dumps(None))
else:
    files = {k: v if isinstance(v, str) else v.decode() for k, v in bundle.files.items()}
    print(json.dumps({"identifier": bundle.identifier, "name": bundle.name, "source": bundle.source,
                      "files": files, "metadata": bundle.metadata or {}}))
"""


def _zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _clawhub_skill(request: Recorded) -> Reply | None:
    slug = request.vendor_path.removeprefix("/api/v1/skills/")
    owner = request.query.get("owner", [None])[0]
    if slug == "shared" and owner is None:
        return Reply({"error": "AMBIGUOUS_SKILL_SLUG"}, 409)
    if slug == "shared":
        return Reply({"skill": {"slug": "shared", "displayName": "Shared"}, "owner": {"handle": owner},
                      "latestVersion": {"version": "2.0.0"}})
    if slug == "lonely":
        return Reply({"slug": "lonely", "owner": {"handle": "solo"}, "tags": {}})
    if slug == "inline":
        return Reply({"slug": "inline", "owner": {"handle": "ann"}, "tags": {"latest": "0.3.0"}})
    return None


def _clawhub_download(request: Recorded) -> Reply:
    slug, version = request.query["slug"][0], request.query["version"][0]
    if slug == "inline":
        return Reply(b"not a zip", headers={"Content-Type": "application/zip"})
    members = {"SKILL.md": SKILL.format(name=slug).encode(), "refs/howto.md": f"{slug} {version}\n".encode(),
               "../escape.md": b"out", "logo.png": b"\x89PNG\r\n\x1a\n\x00\xff\xfe"}
    return Reply(_zip(members), headers={"Content-Type": "application/zip"})


ROUTES: dict[str, Any] = {
    "/clawhub.ai/api/v1/download": _clawhub_download,
    "/clawhub.ai/api/v1/skills/lonely/versions": Reply({"items": [{"version": "1.4.0"}, {"version": "1.3.0"}]}),
    "/clawhub.ai/api/v1/skills/inline/versions/0.3.0": Reply({"version": {"files": [
        {"path": "SKILL.md", "content": SKILL.format(name="inline")},
        {"path": "notes.md", "rawUrl": "https://browse.sh/cdn/inline-notes.md"}]}}),
    "/browse.sh/cdn/inline-notes.md": Reply("Inline notes.\n"),
    "/chat-agents.lobehub.com/travel-guide.json": Reply({
        "identifier": "travel-guide", "meta": {"title": "Travel Guide", "description": "Plans trips.",
                                               "tags": ["travel", "planning"]},
        "config": {"systemRole": "You plan trips step by step."}}),
    "/chat-agents.lobehub.com/blank.json": Reply({"identifier": "blank", "meta": {"title": "Blank"}}),
    "/browse.sh/api/skills": Reply({"skills": [
        {"slug": "airbnb.com/search-listings", "name": "search-listings", "hostname": "airbnb.com",
         "description": "Search Airbnb", "sourceUrl": "https://github.com/x/y/blob/main/SKILL.md"},
        {"slug": "example.org/fill-form", "name": "fill-form", "hostname": "example.org",
         "sourceUrl": "https://raw.githubusercontent.com/x/y/main/fill-form/SKILL.md"}]}),
    "/browse.sh/api/skills/airbnb.com/search-listings": Reply({"skillMdUrl": "https://browse.sh/cdn/airbnb.md"}),
    "/browse.sh/cdn/airbnb.md": Reply(SKILL.format(name="search-listings")),
    "/browse.sh/api/skills/example.org/fill-form": Reply({}),
    "/raw.githubusercontent.com/x/y/main/fill-form/SKILL.md": Reply(SKILL.format(name="fill-form")),
}

CASES = [
    ("clawhub", "@ann/shared"), ("clawhub", "clawhub/lonely"), ("clawhub", "clawhub/inline"),
    ("lobehub", "lobehub/travel-guide"), ("lobehub", "lobehub/blank"),
    ("browse-sh", "browse-sh/airbnb.com/search-listings"), ("browse-sh", "browse-sh/example.org/fill-form"),
]


def _clawhub(request: Recorded) -> Reply | None:
    return _clawhub_skill(request) if request.vendor_path.startswith("/api/v1/skills/") else None


@pytest.fixture
def stand() -> Iterator[StandIn]:
    with StandIn(ROUTES, fallback=_clawhub) as server:
        yield server


def _main(stand: StandIn, registry: str, identifier: str, root: Path) -> Any:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "BENCH_HOME": str(root / "main-home"), "BENCH_CWD": str(root),
           "STANDIN": stand.url, "STANDIN_HOSTS": ",".join(HOSTS), "HERMES_ALLOW_PRIVATE_URLS": "1"}
    (root / "main-home").mkdir(parents=True, exist_ok=True)
    done = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", DRIVER],
                          input=json.dumps({"registry": registry, "identifier": identifier}), capture_output=True,
                          text=True, env=env, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _ours(stand: StandIn, identifier: str, root: Path) -> dict[str, Any]:
    package = hub_sources.fetch(root / "optional", identifier, {}, policy=UrlPolicy(allow_private=True),
                                endpoints=Endpoints(stand.rebase(f"https://{host}" for host in HOSTS)))
    return {"identifier": package.offer.identifier, "name": package.name, "source": package.source,
            "files": {k: v.decode() for k, v in package.files.items()}, "metadata": dict(package.offer.metadata)}


@pytest.mark.parametrize(("registry", "identifier"), CASES)
def test_a_registry_skill_is_fetched_as_main_fetches_it(stand: StandIn, tmp_path: Path, registry: str,
                                                        identifier: str) -> None:
    theirs = _main(stand, registry, identifier, tmp_path)
    assert theirs is not None and "SKILL.md" in theirs["files"]
    assert _ours(stand, identifier, tmp_path) == theirs

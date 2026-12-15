"""`hermes skills search --json`, differential: one recording stand-in answers for every host either side reaches
(the Hermes skills index, browse.sh, skills.sh, clawhub.ai, chat-agents.lobehub.com, GitHub), and both sides read
the same optional-skills folder (`HERMES_OPTIONAL_SKILLS`). `main` runs its own `do_search(..., as_json=True)` with
its HTTP moved there by host (paths kept); this tree runs `hub_index.search` with `Endpoints`.

`main` (tools/skills_hub_search.py `unified_search`): every source searched at once with up to 50 results each; with
the index answering, the registries it covers (GitHub, skills.sh, ClawHub, LobeHub, well-known) are skipped, but
the optional skills, browse.sh's live catalog and the URL source are searched too; results are deduplicated by
identifier (the higher trust kept), stably sorted by trust and cut to `--limit`. Within one trust level `main`'s
order is the order its sources finished in, so rows are compared in order of trust and as a set within each level.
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

from hermes.tools.knowledge.skills import hub_index
from hermes.tools.net import Endpoints, UrlPolicy

pytestmark = [pytest.mark.platforms("linux"), requires_main]
HOSTS = ("hermes-agent.nousresearch.com", "browse.sh", "skills.sh", "www.skills.sh", "clawhub.ai",
         "chat-agents.lobehub.com", "api.github.com", "raw.githubusercontent.com", "codeload.github.com",
         "github.com")
TRUST = {"builtin": 2, "trusted": 1, "community": 0}

DRIVER = r"""
import json, os, sys
from urllib.parse import urlsplit
STAND = os.environ["STANDIN"]
import httpx
_sync = httpx.HTTPTransport.handle_request
def sync(self, request):
    p = urlsplit(str(request.url))
    if not p.netloc.startswith("127.0.0.1"):
        request.url = httpx.URL(f"{STAND}/{p.netloc}{p.path}" + (f"?{p.query}" if p.query else ""))
        request.headers["Host"] = request.url.netloc.decode()
    return _sync(self, request)
httpx.HTTPTransport.handle_request = sync
from hermes_cli.skills_hub import _resolve_short_name, _sources, do_search
from rich.console import Console
case = json.load(sys.stdin)
if case.get("browse"):
    from hermes_cli.skills_hub import _BROWSE_LIMITS, _rank_and_page
    from tools.skills_hub_search import parallel_search_sources
    found, _, _ = parallel_search_sources(_sources(), query="", per_source_limits=_BROWSE_LIMITS,
                                          source_filter=case["source"], overall_timeout=30)
    deduped = _rank_and_page(found, 1, 20)[0]
    print(json.dumps([{"name": r.name, "identifier": r.identifier, "source": r.source, "trust_level": r.trust_level,
                       "description": r.description} for r in deduped]))
elif case.get("resolve"):
    print(json.dumps(_resolve_short_name(case["query"], _sources(), Console(file=sys.stderr))))
else:
    do_search(case["query"], source=case["source"], limit=case["limit"], as_json=True)
"""


def _row(name: str, source: str, identifier: str, trust: str, description: str = "", **more: Any) -> dict[str, Any]:
    return {"name": name, "description": description or f"{name} does things", "source": source,
            "identifier": identifier, "trust_level": trust, "repo": more.pop("repo", ""), "path": more.pop("path", ""),
            "tags": more.pop("tags", []), "extra": more.pop("extra", {}), **more}


INDEX = {"version": 3, "skill_count": 9, "skills": [
    _row("pdf-reader", "official", "official/research/pdf-reader", "builtin", "Read PDF files",
         repo="NousResearch/hermes-agent", path="optional-skills/research/pdf-reader"),
    _row("pdf", "github", "anthropics/skills/skills/pdf", "trusted", "Work with PDF documents",
         repo="anthropics/skills", path="skills/pdf", extra={"provider": "Anthropic"}),
    _row("pdf-tables", "github", "K-Dense-AI/agent-skills/skills/pdf-tables", "community", "Tables out of a PDF",
         repo="K-Dense-AI/agent-skills", path="skills/pdf-tables"),
    _row("pdf-merge", "skills.sh", "skills-sh/acme/docs/pdf-merge", "community", "Merge PDFs",
         repo="acme/docs", path="pdf-merge", resolved_github_id="acme/docs/skills/pdf-merge"),
    _row("PDF Signer", "clawhub", "pdf-signer", "community", "Sign a pdf"),
    _row("pdf-helper", "lobehub", "lobehub/pdf-helper", "community", "Answers questions about a PDF",
         tags=["pdf", "documents"]),
    _row("compress", "browse-sh", "browse-sh/ilovepdf.com/compress-abc123", "community",
         "Compress a PDF on ilovepdf.com"),
    _row("weather-now", "clawhub", "weather-now", "community", "Today's weather"),
    # 60 rows another provider ranks first for "form": a cut before the provider filter would leave none of OpenAI's.
    *(_row(f"form-filler-{i}", "github", f"example/fillers/skills/form-filler-{i}", "community", "Filler",
           repo="example/fillers", path=f"skills/form-filler-{i}", extra={"provider": "Example"}) for i in range(60)),
    _row("notes", "github", "someone/skills/skills/notes", "community", "Other notes",
         repo="someone/skills", path="skills/notes"),
    _row("pdf-forms", "github", "openai/skills/skills/pdf-forms", "trusted", "Fill PDF forms",
         repo="openai/skills", path="skills/pdf-forms", extra={"provider": "OpenAI"}),
    _row("spreadsheet", "github", "openai/skills/skills/spreadsheet", "trusted", "Edit a pdf export of a sheet",
         repo="openai/skills", path="skills/spreadsheet", extra={"provider": "OpenAI"}),
]}
BROWSE = {"skills": [
    {"slug": "ilovepdf.com/compress-abc123", "name": "compress", "hostname": "ilovepdf.com",
     "description": "Compress a PDF on ilovepdf.com", "category": "documents", "tags": ["pdf"]},
    {"slug": "smallpdf.com/merge-def456", "name": "merge", "hostname": "smallpdf.com",
     "description": "Merge PDF files on smallpdf.com", "category": "documents"},
    {"slug": "airbnb.com/search-ghi789", "name": "search-listings", "hostname": "airbnb.com",
     "description": "Search Airbnb"},
]}
OPTIONAL = {
    "research/pdf-reader": "---\nname: pdf-reader\ndescription: Read PDF files\nmetadata:\n  hermes:\n"
                           "    tags: [pdf, documents]\n---\n\n# PDF reader\n",
    "productivity/notes": "---\nname: notes\ndescription: Keep notes\n---\n\n# Notes\n",
}
# The registries the index lags: asked when it has nothing for the words, or when --source names one.
SKILLS_SH = {"skills": [{"id": "acme/zoo/zebra-care", "name": "zebra-care", "installs": 1234},
                        {"source": "anthropics/skills", "skillId": "zebra-docs", "name": "zebra-docs"},
                        {"id": "too/short"}]}
CLAW_PAGES = {"": {"items": [{"slug": "zebra-stripes", "displayName": "Zebra Stripes", "summary": "Paint stripes",
                              "owner": {"handle": "zed"}, "tags": {"latest": "1.0.0", "art": "x"}},
                             {"slug": "horse-care", "displayName": "Horse care", "summary": "Not a zebra at all"}],
                   "nextCursor": "p2"},
              "p2": {"items": [{"slug": "zebra-run", "name": "zebra-run", "description": "Run like a zebra"},
                               {"slug": "kitchen", "displayName": "Kitchen"}], "nextCursor": None}}
CLAW_SKILLS = {"zebra-stripes": {"skill": {"slug": "zebra-stripes", "displayName": "Zebra Stripes",
                                           "summary": "Paint stripes"}, "owner": {"handle": "zed"}}}
LOBEHUB = {"agents": [{"identifier": "zebra-guide", "meta": {"title": "Zebra Guide", "description": "All about zebras",
                                                             "tags": ["animals"]}},
                      {"identifier": "chef", "meta": {"title": "Chef", "description": "Cooks", "tags": ["food"]}}]}


def _clawhub(request: Recorded) -> Reply | None:
    path = request.vendor_path
    if path == "/api/v1/skills" and "search" not in request.query:
        return Reply(CLAW_PAGES[request.query.get("cursor", [""])[0]])
    if path == "/api/v1/skills":
        return Reply({"items": []})
    slug = path.removeprefix("/api/v1/skills/")
    return Reply(CLAW_SKILLS[slug]) if slug in CLAW_SKILLS else Reply({"error": "not found"}, 404)


# Default taps `main`'s GitHubSource lists for --source github (the rest answer 404): one folder deep under the tap's
# path, a folder starting with `.` or `_` skipped, a folder with no SKILL.md skipped, front matter or folder name.
REPOS: dict[str, dict[str, str]] = {
    "anthropics/skills": {
        "skills/pdf/SKILL.md": "---\nname: pdf\ndescription: Work with PDF documents\n---\n\n# PDF\n",
        "skills/_drafts/SKILL.md": "---\nname: pdf-draft\ndescription: a pdf draft\n---\n",
        "skills/deep/pdf-nested/SKILL.md": "---\nname: pdf-nested\ndescription: pdf too deep\n---\n",
        "skills/no-manifest/README.md": "pdf\n",
        "skills/tagged/SKILL.md": "---\nname: tagged\ndescription: Docs\nmetadata:\n  hermes:\n    tags: [PDF]\n---\n",
        "skills/plain/SKILL.md": "# a pdf skill with no front matter\n"},
    "openai/skills": {
        "skills/.curated/pdf-forms/SKILL.md": "---\nname: pdf-forms\ndescription: Fill PDF forms\n---\n",
        "skills/.system/sheet/SKILL.md": "---\nname: sheet\ndescription: Spreadsheets\ntags: [pdf]\n---\n"},
    "garrytan/gstack": {"pdf-browse/SKILL.md": "---\ndescription: Browse PDFs\n---\n"},
    # The official repository's live branch: one optional skill this install has, two it does not.
    "NousResearch/hermes-agent": {
        "optional-skills/research/pdf-reader/SKILL.md": "---\nname: pdf-reader\n---\n",
        "optional-skills/research/pdf-live/SKILL.md": "---\nname: pdf-live\n---\n",
        "optional-skills/media/zebra-film/SKILL.md": "---\nname: zebra-film\n---\n"},
}


def _github(request: Recorded) -> Reply:
    parts = request.vendor_path.strip("/").split("/")
    if request.host == "codeload.github.com" and "/".join(parts[:2]) in REPOS:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for path, text in sorted(REPOS["/".join(parts[:2])].items()):
                archive.writestr(f"{parts[1]}-main/{path}", text)
        return Reply(buffer.getvalue(), headers={"Content-Type": "application/zip"})
    if request.host == "api.github.com" and parts[:1] == ["repos"] and "/".join(parts[1:3]) in REPOS:
        if len(parts) == 3:
            return Reply({"default_branch": "main"})
        if parts[3:5] == ["git", "trees"]:
            return Reply({"sha": "0" * 40, "truncated": False, "tree": [
                {"path": p, "type": "blob", "mode": "100644"} for p in REPOS["/".join(parts[1:3])]]})
        files, path = REPOS["/".join(parts[1:3])], "/".join(parts[4:]) if parts[3:4] == ["contents"] else None
        if path in files:
            return Reply(files[path], headers={"Content-Type": "text/plain"})
        if path is not None:
            below = {f.removeprefix(f"{path}/" if path else "").split("/")[0]: f for f in files
                     if f.startswith(f"{path}/" if path else "") and "/" in f.removeprefix(f"{path}/" if path else "")}
            if below:
                return Reply([{"name": name, "type": "dir", "path": f"{path}/{name}".strip("/")} for name in below])
    return Reply({"message": "Not Found"}, 404)


def _fallback(request: Recorded) -> Reply | None:
    if request.host == "clawhub.ai":
        return _clawhub(request)
    return _github(request) if request.host in ("api.github.com", "codeload.github.com") else None


ROUTES = {
    "/hermes-agent.nousresearch.com/docs/api/skills-index.json": Reply(INDEX),
    "/browse.sh/api/skills": Reply(BROWSE),
    "/skills.sh/api/search": Reply(SKILLS_SH),
    "/chat-agents.lobehub.com/index.json": Reply(LOBEHUB),
}


@pytest.fixture
def stand() -> Iterator[StandIn]:
    with StandIn(ROUTES, fallback=_fallback) as server:
        yield server


@pytest.fixture
def optional(tmp_path: Path) -> Path:
    root = tmp_path / "optional-skills"
    for relative, text in OPTIONAL.items():
        (root / relative).mkdir(parents=True)
        (root / relative / "SKILL.md").write_text(text)
    return root


def _main(stand: StandIn, optional: Path, root: Path, query: str, source: str, limit: int, *,
          resolve: bool = False, browse: bool = False) -> Any:
    home = root / "main-home"
    home.mkdir(parents=True, exist_ok=True)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "BENCH_HOME": str(home), "BENCH_CWD": str(root),
           "STANDIN": stand.url, "HERMES_OPTIONAL_SKILLS": str(optional), "HERMES_ALLOW_PRIVATE_URLS": "1"}
    done = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", DRIVER],
                          input=json.dumps({"query": query, "source": source, "limit": limit, "resolve": resolve,
                                            "browse": browse}),
                          capture_output=True,
                          text=True, env=env, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout)


def _ours(stand: StandIn, optional: Path, root: Path, query: str, source: str, limit: int) -> list[dict[str, Any]]:
    local = root / "ours-home" / "skills"
    local.mkdir(parents=True, exist_ok=True)
    result = hub_index.search(local, {"HERMES_OPTIONAL_SKILLS": str(optional)}, query, source=source, limit=limit,
                              policy=UrlPolicy(allow_private=True),
                              endpoints=Endpoints(stand.rebase(f"https://{host}" for host in HOSTS)))
    return [{"name": r.name, "identifier": r.identifier, "source": r.source, "trust_level": r.trust,
             "description": r.description} for r in result.rows]


def _by_trust(rows: list[dict[str, Any]]) -> list[tuple[str, list[str]]]:
    """The trust levels in order, each with its rows as a sorted set (`main`'s order within a level is a race)."""
    levels: list[tuple[str, list[str]]] = []
    for row in rows:
        if not levels or levels[-1][0] != row["trust_level"]:
            levels.append((row["trust_level"], []))
        levels[-1][1].append(json.dumps(row, sort_keys=True))
    return [(trust, sorted(items)) for trust, items in levels]


CASES = {
    "index-hit-with-official-and-browse-sh": ("pdf", "all", 50),
    "exact-name-first-within-the-index": ("compress", "all", 50),
    "a-provider-word": ("openai", "all", 50),
    "cut-to-the-limit-keeps-the-higher-trust": ("pdf", "all", 3),
    "index-miss-asks-the-registries": ("zebra", "all", 50),
    "two-words-that-spell-a-clawhub-slug": ("zebra stripes", "all", 50),
    "source-clawhub": ("zebra", "clawhub", 50),
    "source-lobehub": ("zebra", "lobehub", 50),
    "source-skills-sh": ("zebra", "skills-sh", 50),
    "a-provider-narrows-before-the-cut": ("pdf", "openai", 1),
    "a-provider-with-no-match-asks-no-registry": ("zebra", "openai", 50),
    "a-provider-is-not-crowded-out": ("form", "openai", 50),
    "source-hermes-index": ("pdf", "hermes-index", 50),
    "source-official": ("pdf", "official", 50),
    "source-browse-sh": ("airbnb", "browse-sh", 50),
    "source-github-lists-the-default-taps": ("pdf", "github", 50),
    "source-well-known-without-a-url": ("pdf", "well-known", 50),
}


@pytest.mark.parametrize("case", CASES)
def test_search_finds_what_main_finds(stand: StandIn, optional: Path, tmp_path: Path, case: str) -> None:
    query, source, limit = CASES[case]
    theirs = _main(stand, optional, tmp_path, query, source, limit)
    ours = _ours(stand, optional, tmp_path, query, source, limit)
    assert theirs or "no-match" in case, "main found nothing: the fixture does not exercise the case"
    if case in ("index-hit-with-official-and-browse-sh", "source-official"):   # landed on live main since the cut
        assert {r["identifier"] for r in theirs} >= {"official/research/pdf-live"}, theirs
        assert "official/research/pdf-reader" in {r["identifier"] for r in theirs}
    if source == "github":
        assert {r["name"] for r in theirs if r["source"] == "github"} == {"pdf", "tagged", "pdf-forms", "sheet",
                                                                          "pdf-browse"}, theirs
    assert _by_trust(ours) == _by_trust(theirs), json.dumps({"main": theirs, "ours": ours}, indent=1)


NAMES = {
    "a-registry-title-by-its-slug": "pdf-signer",        # ClawHub's row reads "PDF Signer"
    "one-exact-name": "pdf",
    "one-row-from-two-sources": "compress",              # the index row and browse.sh's live row are one
    "the-official-one-among-several": "notes",
    "no-exact-match": "pdf-",
    "nothing-anywhere": "qqqqqq",
}


@pytest.mark.parametrize("case", NAMES)
def test_a_short_name_resolves_as_main_resolves_it(stand: StandIn, optional: Path, tmp_path: Path,
                                                   case: str) -> None:
    """`hermes skills install <name>` (no `/`): `main`'s _resolve_short_name picks the identifier it installs, or
    refuses ("" there, a ValueError here) when the name is ambiguous or matches nothing exactly."""
    name = NAMES[case]
    theirs = _main(stand, optional, tmp_path, name, "all", 20, resolve=True)
    try:
        ours = hub_index.named(tmp_path / "ours-home" / "skills", {"HERMES_OPTIONAL_SKILLS": str(optional)}, name,
                               policy=UrlPolicy(allow_private=True),
                               endpoints=Endpoints(stand.rebase(f"https://{host}" for host in HOSTS))).identifier
    except ValueError:
        ours = ""
    assert ours == theirs


def test_a_resolved_registry_slug_is_fetched_from_its_registry(stand: StandIn, optional: Path, tmp_path: Path) -> None:
    """The bare slug a ClawHub row carries is installed from ClawHub (`clawhub/<slug>`), never read as an optional
    skill's name; an optional skill's own name never leaves this install."""
    def target(name: str) -> str:
        return hub_index.target(tmp_path / "skills", {"HERMES_OPTIONAL_SKILLS": str(optional)}, name,
                                policy=UrlPolicy(allow_private=True),
                                endpoints=Endpoints(stand.rebase(f"https://{host}" for host in HOSTS)))

    assert target("pdf-signer") == "clawhub/pdf-signer"
    before = len(stand.requests)
    assert target("pdf-reader") == "official/research/pdf-reader" and len(stand.requests) == before
    assert target("anthropics/skills/skills/pdf") == "anthropics/skills/skills/pdf"


def test_browse_lists_every_source_as_main_browses(stand: StandIn, optional: Path, tmp_path: Path) -> None:
    """`hermes skills browse` (an empty query): `main` asks each source with its _BROWSE_LIMITS (the index whole, not
    50 rows; #41413), one row per identifier, by trust. Compared as sets within each trust level."""
    theirs = _main(stand, optional, tmp_path, "", "all", 0, browse=True)
    result = hub_index.search(tmp_path / "ours-home" / "skills", {"HERMES_OPTIONAL_SKILLS": str(optional)}, "",
                              policy=UrlPolicy(allow_private=True), each=hub_index.BROWSE,
                              endpoints=Endpoints(stand.rebase(f"https://{host}" for host in HOSTS)))
    ours = [{"name": r.name, "identifier": r.identifier, "source": r.source, "trust_level": r.trust,
             "description": r.description} for r in result.rows]
    assert len(theirs) > 50
    assert _by_trust(ours) == _by_trust(theirs), json.dumps({"main": theirs, "ours": ours}, indent=1)

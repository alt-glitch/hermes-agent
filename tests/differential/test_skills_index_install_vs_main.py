"""`hermes skills install|inspect <identifier>` for a skill the Skills index lists, differential: one recording
stand-in answers for the index, the GitHub API and raw files (`main`'s GitHubSource) and codeload archives (this
tree), each repository served the same way to both. `main` resolves the identifier through its own source router
(`_resolve_source_meta_and_bundle`, the call `do_install` and `do_inspect` make); this tree through
`hub_index.fetch`. Each case compares the identifier, the name the skill installs under, its source and its files.

`main` (tools/skills_hub_official.py HermesIndexSource.fetch, asked right after the optional skills): an identifier
the index lists is fetched from the directory the index names (`resolved_github_id`, then `repo/path`), never by
looking for a same-named folder first (76019320fb); a skills.sh row whose directory is not there is found in its
repository: the first folder named after the slug, a lone generic folder (`skills/`) installed under the slug, or
a SKILL.md at the repository root (f8d479b69b, b6058d755b, d2c05341fc); a GitHub row whose directory is gone stays
gone, and a lone folder with another name never answers for the slug (429f966018).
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
HOSTS = ("hermes-agent.nousresearch.com", "api.github.com", "raw.githubusercontent.com", "codeload.github.com",
         "github.com", "skills.sh", "www.skills.sh")


def _skill(name: str, marker: str) -> str:
    return f"---\nname: {name}\ndescription: {marker}\n---\n\n# {name}\n\n{marker}\n"


# Each repository: its files by path. The tree, the raw files and the archive are all made from it.
REPOS: dict[str, dict[str, str]] = {
    # A folder named after the slug at the top, and the folder the index resolved deeper down.
    "acme/kit": {"tidy/SKILL.md": _skill("tidy", "the same-named decoy"),
                 "skills/clean/tidy/SKILL.md": _skill("tidy", "the indexed skill"),
                 "skills/clean/tidy/notes.md": "indexed notes\n"},
    # Two folders named after the slug: `main` takes the first in the tree.
    "acme/deep": {"a/widget/SKILL.md": _skill("widget", "first widget"),
                  "b/widget/SKILL.md": _skill("widget", "second widget")},
    # One skill in a generic folder: installed under the slug, not as `skills`.
    "acme/solo": {"skills/SKILL.md": _skill("helper", "generic folder"), "README.md": "solo\n"},
    # One SKILL.md at the repository root.
    "acme/rooty": {"SKILL.md": _skill("disk-cleaner", "at the root"), "scripts/run.sh": "echo run\n"},
    # The indexed GitHub folder is gone; another skill remains.
    "acme/moved": {"skills/new/SKILL.md": _skill("new", "a different skill")},
    # A lone folder with another name.
    "acme/named": {"skills/bar/SKILL.md": _skill("bar", "not foo")},
    # The official repository's live branch: optional skills that landed after this install was cut, one of them a
    # catalog stub pointing at a folder another repository maintains.
    "NousResearch/hermes-agent": {
        "optional-skills/research/new-skill/SKILL.md": _skill("new-skill", "landed on live main"),
        "optional-skills/research/new-skill/scripts/run.py": "print('run')\n",
        "optional-skills/research/new-skill/.hidden": "never shipped\n",
        "optional-skills/vendors/kit-tidy/SKILL.md": "---\nname: kit-tidy\ndescription: stub\nmetadata:\n  hermes:\n"
                                                 "    upstream: {repo: acme/kit, path: skills/clean/tidy}\n---\n",
        "README.md": "hermes\n"},
}
INDEX = {"version": 1, "skills": [
    {"name": "tidy", "description": "Tidy up", "source": "skills.sh", "identifier": "skills-sh/acme/kit/tidy",
     "trust_level": "community", "repo": "acme/kit", "path": "tidy",
     "resolved_github_id": "acme/kit/skills/clean/tidy"},
    {"name": "widget", "description": "Widgets", "source": "skills.sh", "identifier": "skills-sh/acme/deep/widget",
     "trust_level": "community", "repo": "acme/deep", "path": "widget"},
    {"name": "helper", "description": "Helps", "source": "skills.sh", "identifier": "skills-sh/acme/solo/helper",
     "trust_level": "community", "repo": "acme/solo", "path": "helper"},
    {"name": "disk-cleaner", "description": "Cleans", "source": "skills.sh",
     "identifier": "skills-sh/acme/rooty/disk-cleaner", "trust_level": "community", "repo": "acme/rooty",
     "path": "disk-cleaner"},
    {"name": "old", "description": "Gone", "source": "github", "identifier": "github/acme/moved/skills/old",
     "trust_level": "community", "repo": "acme/moved", "path": "skills/old"},
    {"name": "foo", "description": "Foo", "source": "skills.sh", "identifier": "skills-sh/acme/named/foo",
     "trust_level": "community", "repo": "acme/named", "path": "foo"},
]}
REVISION = "0123456789abcdef0123456789abcdef01234567"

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
from hermes_cli.skills_hub import _resolve_source_meta_and_bundle, _sources
_, bundle, _ = _resolve_source_meta_and_bundle(sys.stdin.read().strip(), _sources())
if bundle is None:
    print(json.dumps(None))
else:
    files = {k: v if isinstance(v, str) else v.decode() for k, v in bundle.files.items()}
    print(json.dumps({"identifier": bundle.identifier, "name": bundle.name, "source": bundle.source,
                      "files": files}))
"""


def _archive(repo: str) -> bytes:
    buffer = io.BytesIO()
    top = repo.split("/")[1] + "-main/"
    with zipfile.ZipFile(buffer, "w") as archive:
        for path in sorted(REPOS[repo]):
            archive.writestr(top + path, REPOS[repo][path])
    return buffer.getvalue()


def _tree(repo: str) -> list[dict[str, str]]:
    paths = set(REPOS[repo])
    folders = {"/".join(p.split("/")[:i]) for p in paths for i in range(1, p.count("/") + 1)}
    return ([{"path": p, "type": "blob", "mode": "100644", "sha": "0" * 40} for p in sorted(paths)]
            + [{"path": f, "type": "tree", "mode": "040000", "sha": "0" * 40} for f in sorted(folders)])


def _github(request: Recorded) -> Reply | None:
    parts = request.vendor_path.strip("/").split("/")
    if request.host == "codeload.github.com" and len(parts) >= 3 and "/".join(parts[:2]) in REPOS:
        return Reply(_archive("/".join(parts[:2])), headers={"Content-Type": "application/zip"})
    if request.host == "raw.githubusercontent.com" and len(parts) >= 4:
        repo, path = "/".join(parts[:2]), "/".join(parts[3:])
        if parts[2] == REVISION and path in REPOS.get(repo, {}):
            return Reply(REPOS[repo][path], headers={"Content-Type": "text/plain"})
        return Reply("404: Not Found", 404, headers={"Content-Type": "text/plain"})
    if request.host == "api.github.com" and parts[:1] == ["repos"] and "/".join(parts[1:3]) in REPOS:
        repo = "/".join(parts[1:3])
        if len(parts) == 3:
            return Reply({"full_name": repo, "default_branch": "main"})
        if parts[3:5] == ["git", "trees"]:
            return Reply({"sha": REVISION, "truncated": False, "tree": _tree(repo)})
        if parts[3:4] == ["contents"] and "/".join(parts[4:]) in REPOS[repo]:   # main's unpinned raw read
            return Reply(REPOS[repo]["/".join(parts[4:])], headers={"Content-Type": "text/plain"})
    return Reply({"message": "Not Found"}, 404)


@pytest.fixture
def stand() -> Iterator[StandIn]:
    with StandIn({"/hermes-agent.nousresearch.com/docs/api/skills-index.json": Reply(INDEX)},
                 fallback=_github) as server:
        yield server


def _main(stand: StandIn, identifier: str, root: Path) -> Any:
    home = root / "main-home"
    home.mkdir(parents=True, exist_ok=True)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "BENCH_HOME": str(home), "BENCH_CWD": str(root),
           "STANDIN": stand.url, "STANDIN_HOSTS": ",".join(HOSTS), "HERMES_ALLOW_PRIVATE_URLS": "1",
           "HERMES_OPTIONAL_SKILLS": str(root / "optional"), "GITHUB_TOKEN": "", "GH_TOKEN": "",
           "GH_CONFIG_DIR": str(root / "no-gh")}
    done = subprocess.run([str(launcher()), str(venv() / "bin" / "python"), "-c", DRIVER], input=identifier,
                          capture_output=True, text=True, env=env, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _ours(stand: StandIn, identifier: str, root: Path) -> Any:
    local = root / "ours-home" / "skills"
    local.mkdir(parents=True, exist_ok=True)
    try:
        package = hub_index.fetch(local, {"HERMES_OPTIONAL_SKILLS": str(root / "optional")}, identifier,
                                  policy=UrlPolicy(allow_private=True),
                                  endpoints=Endpoints(stand.rebase(f"https://{host}" for host in HOSTS)))
    except ValueError:
        return None
    return {"identifier": package.offer.identifier, "name": package.name, "source": package.source,
            "files": {k: v.decode() for k, v in package.files.items()}}


CASES = {
    "the-index-directory-not-a-same-named-folder": ("skills-sh/acme/kit/tidy", "the indexed skill"),
    "an-identifier-without-its-source-prefix": ("acme/kit/tidy", "the indexed skill"),
    "unresolved-slug-first-folder-in-the-tree": ("skills-sh/acme/deep/widget", "first widget"),
    "a-lone-generic-folder-under-the-slug": ("skills-sh/acme/solo/helper", "generic folder"),
    "a-skill-at-the-repository-root": ("skills-sh/acme/rooty/disk-cleaner", "at the root"),
    "a-gone-github-folder-stays-gone": ("github/acme/moved/skills/old", None),
    "a-lone-folder-with-another-name-is-not-the-slug": ("skills-sh/acme/named/foo", None),
    "an-official-skill-only-on-live-main": ("official/research/new-skill", "landed on live main"),
    "an-official-skill-on-live-main-by-its-name": ("official/new-skill", "landed on live main"),
    "a-live-catalog-stub-installs-its-upstream": ("official/vendors/kit-tidy", "the indexed skill"),
    "the-official-skill-of-that-name-comes-first": ("skills-sh/acme/kit/new-skill", "landed on live main"),
    "a-shipped-official-skill-of-that-name-comes-first": ("github/acme/kit/shipped-one", "shipped with this install"),
    "an-official-skill-nowhere": ("official/research/missing", None),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_an_indexed_skill_is_fetched_from_where_main_fetches_it(stand: StandIn, tmp_path: Path, case: str) -> None:
    identifier, marker = CASES[case]
    shipped = tmp_path / "optional" / "productivity" / "shipped-one"
    shipped.mkdir(parents=True)
    (shipped / "SKILL.md").write_text(_skill("shipped-one", "shipped with this install"))
    theirs = _main(stand, identifier, tmp_path)
    if marker is None:
        assert theirs is None
    else:
        assert theirs is not None and marker in theirs["files"]["SKILL.md"]
    assert _ours(stand, identifier, tmp_path) == theirs

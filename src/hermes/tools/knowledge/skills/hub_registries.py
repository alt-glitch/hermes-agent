"""Skills from the three registries `main` reads besides GitHub and well-known sites: ClawHub (clawhub.ai's
API), LobeHub (chat-agents.lobehub.com: system-prompt agents, turned into a SKILL.md on fetch) and browse.sh
(site-specific browser-automation skills). Every skill from them is community trust (ClawHub's own vetting let
341 malicious skills through in February 2026).

Identifiers are `main`'s: `clawhub/<slug>`, `@<owner>/<slug>` (what an install records), `<owner>/skills/<slug>`
(a ClawHub page path); `lobehub/<agent>`; `browse-sh/<slug>` (a slug may hold a slash: `airbnb.com/search`).
A GitHub-style `owner/repo/path` is never ClawHub's: claiming it by its last segment would install another
author's skill of the same name.
"""

import io
import json
import re
import zipfile
from collections.abc import Mapping
from urllib.parse import quote, urlsplit

from hermes.tools.net import Endpoints, Http, HttpError

CLAWHUB = "https://clawhub.ai/api/v1"
LOBEHUB = "https://chat-agents.lobehub.com"
BROWSE_SH = "https://browse.sh/api/skills"
CLAWHUB_ZIP_MAX = 25 * 1024 * 1024
CLAWHUB_FILE_MAX = 500_000  # a larger archive member is a binary, skipped as `main` skips it
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_BROWSE_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9][A-Za-z0-9._-]*)*")
REGISTRIES = ("clawhub", "lobehub", "browse-sh")


def clawhub_id(identifier: str) -> tuple[str, str | None] | None:
    """(slug, owner or None) for a ClawHub identifier, else None."""
    raw = identifier.strip()
    had_at = raw.startswith("@")
    stripped = raw.removeprefix("@").removeprefix("clawhub/")
    if stripped.startswith("@"):  # clawhub/@owner/slug
        had_at, stripped = True, stripped.removeprefix("@")
    parts = [part for part in stripped.split("/") if part]
    if len(parts) == 1:
        owner, slug = None, parts[0]
    elif (len(parts) == 2 and had_at) or (len(parts) == 3 and parts[1].lower() == "skills"):
        owner, slug = parts[0], parts[-1]
    else:
        return None
    if not _SLUG.fullmatch(slug) or (owner is not None and not _SLUG.fullmatch(owner)):
        return None
    return slug, owner


def registry_of(identifier: str) -> str | None:
    """Which registry an identifier names explicitly (a bare slug names none: it is an official skill's)."""
    if identifier.startswith("lobehub/"):
        return "lobehub"
    if identifier.startswith("browse-sh/"):
        return "browse-sh"
    if identifier.startswith(("clawhub/", "@")) or (identifier.count("/") == 2 and "/skills/" in identifier):
        return "clawhub" if clawhub_id(identifier) else None
    return None


def _json(http: Http, endpoints: Endpoints, url: str, params: Mapping[str, object] | None = None) -> object:
    try:
        return json.loads(http.get(endpoints.url(url), params=params, timeout=30, max_bytes=16 * 1024 * 1024).body)
    except ValueError:
        return None


def _first_text(*values: object) -> str:
    return next((v for v in values if isinstance(v, str) and v), "")


# --- ClawHub --------------------------------------------------------------------------------------------


def _clawhub_owner(data: Mapping[str, object]) -> str:
    owner = data.get("owner")
    return _first_text(owner.get("handle") if isinstance(owner, dict) else owner, data.get("ownerHandle"))


def _clawhub_detail(slug: str, owner: str | None, http: Http, endpoints: Endpoints) -> Mapping[str, object]:
    """The skill's payload; a slug several owners claim answers 409 unless `?owner=` picks one."""
    data = _json(http, endpoints, f"{CLAWHUB}/skills/{quote(slug)}", {"owner": owner} if owner else None)
    if isinstance(data, dict) and isinstance(data.get("skill"), dict):
        data = {**data["skill"], **{k: v for k, v in data.items() if k != "skill"}}
    if not isinstance(data, dict):
        raise ValueError(f"ClawHub has no skill {slug!r}.")
    if owner and (found := _clawhub_owner(data)) and found.lower() != owner.lower():
        raise ValueError(f"ClawHub's {slug!r} belongs to {found!r}, not {owner!r}.")
    return data


def _clawhub_version(slug: str, owner: str | None, data: Mapping[str, object], http: Http,
                     endpoints: Endpoints) -> str:
    latest, tags = data.get("latestVersion"), data.get("tags")
    if version := _first_text(latest.get("version") if isinstance(latest, dict) else None,
                              tags.get("latest") if isinstance(tags, dict) else None):
        return version
    listed = _json(http, endpoints, f"{CLAWHUB}/skills/{quote(slug)}/versions", {"owner": owner} if owner else None)
    listed = listed.get("items") if isinstance(listed, dict) else listed
    if isinstance(listed, list) and listed and isinstance(listed[0], dict):
        return _first_text(listed[0].get("version"))
    return ""


def _clawhub_zip(slug: str, version: str, owner: str | None, http: Http, endpoints: Endpoints) -> dict[str, bytes]:
    """The archive's text files under their member names (the caller drops names that leave the skill)."""
    try:
        archive = http.get(endpoints.url(f"{CLAWHUB}/download"), timeout=30, max_bytes=CLAWHUB_ZIP_MAX,
                           params={"slug": slug, "version": version, "owner": owner}).body
        package = zipfile.ZipFile(io.BytesIO(archive))
    except (HttpError, zipfile.BadZipFile):
        return {}
    files = {}
    for member in package.infolist():
        if member.is_dir() or member.file_size > CLAWHUB_FILE_MAX:
            continue
        data = package.read(member)
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            continue  # a binary is skipped, as `main` skips it
        files[member.filename] = data
    return files


def _clawhub_listed(version: Mapping[str, object], http: Http, endpoints: Endpoints) -> dict[str, bytes]:
    """Files a version payload carries inline or links to (the fallback when the archive is unusable)."""
    listed = version.get("files")
    if isinstance(listed, dict):
        return {k: v.encode() for k, v in listed.items() if isinstance(v, str)}
    files = {}
    for row in listed if isinstance(listed, list) else []:
        if not isinstance(row, dict) or not isinstance(name := row.get("path") or row.get("name"), str) or not name:
            continue
        if isinstance(inline := row.get("content"), str):
            files[name] = inline.encode()
        elif (url := _first_text(row.get("rawUrl"), row.get("downloadUrl"), row.get("url"))).startswith("http"):
            try:
                files[name] = http.get(endpoints.url(url), timeout=30).body
            except HttpError:
                continue
    return files


def clawhub(identifier: str, http: Http, endpoints: Endpoints) -> tuple[str, str, dict[str, bytes]]:
    """(the identifier to record, the skill's name, its files) for a ClawHub skill's latest version."""
    parsed = clawhub_id(identifier)
    if parsed is None:
        raise ValueError(f"{identifier!r} is not a ClawHub skill.")
    slug, owner = parsed
    data = _clawhub_detail(slug, owner, http, endpoints)
    owner = owner or _clawhub_owner(data) or None
    version = _clawhub_version(slug, owner, data, http, endpoints)
    if not version:
        raise ValueError(f"ClawHub gives no version of {slug!r}.")
    files = _clawhub_zip(slug, version, owner, http, endpoints)
    if "SKILL.md" not in files:
        detail = _json(http, endpoints, f"{CLAWHUB}/skills/{quote(slug)}/versions/{quote(version)}",
                       {"owner": owner} if owner else None)
        if isinstance(detail, dict):
            files = _clawhub_listed(detail, http, endpoints) or files
            if "SKILL.md" not in files and isinstance(nested := detail.get("version"), dict):
                files = _clawhub_listed(nested, http, endpoints) or files
    if "SKILL.md" not in files:
        raise ValueError(f"ClawHub's {slug!r} {version} has no SKILL.md.")
    return (f"@{owner}/{slug}" if owner else slug), slug, files


# --- LobeHub --------------------------------------------------------------------------------------------


def lobehub_skill(agent: Mapping[str, object]) -> bytes:
    """`main`'s SKILL.md for a LobeHub agent: frontmatter, title, description, its system role."""
    meta = agent.get("meta", agent)
    meta = meta if isinstance(meta, dict) else {}
    identifier = agent.get("identifier", "lobehub-agent")
    title = meta.get("title", identifier)
    description = meta.get("description", "")
    tags = meta.get("tags", [])
    config = agent.get("config", {})
    role = config.get("systemRole", "") if isinstance(config, dict) else ""
    front = ["---", f"name: {identifier}", f"description: {str(description)[:500]}", "metadata:", "  hermes:",
             f"    tags: [{', '.join(str(t) for t in (tags if isinstance(tags, list) else []))}]", "  lobehub:",
             "    source: lobehub", "---"]
    body = [f"# {title}", "", description, "", "## Instructions", "", role or "(No system role defined)"]
    return ("\n".join(front) + "\n\n" + "\n".join(str(line) for line in body) + "\n").encode()


def lobehub(identifier: str, http: Http, endpoints: Endpoints) -> tuple[str, str, dict[str, bytes]]:
    agent_id = identifier.removeprefix("lobehub/")
    if not _SLUG.fullmatch(agent_id):
        raise ValueError(f"{identifier!r} is not a LobeHub agent.")
    data = _json(http, endpoints, f"{LOBEHUB}/{agent_id}.json")
    if not isinstance(data, dict):
        raise ValueError(f"LobeHub has no agent {agent_id!r}.")
    return f"lobehub/{agent_id}", agent_id, {"SKILL.md": lobehub_skill(data)}


# --- browse.sh ------------------------------------------------------------------------------------------


def browse_sh(identifier: str, http: Http, endpoints: Endpoints) -> tuple[str, str, dict[str, bytes], dict]:
    """(identifier, name, files, lock metadata) for a browse.sh skill: the catalog names it, its detail gives the
    SKILL.md's URL (else a raw.githubusercontent.com `sourceUrl`)."""
    slug = identifier.removeprefix("browse-sh/")
    if not _BROWSE_SLUG.fullmatch(slug) or ".." in slug.split("/"):
        raise ValueError(f"{identifier!r} is not a browse.sh skill.")
    catalog = _json(http, endpoints, BROWSE_SH)
    rows = catalog.get("skills") if isinstance(catalog, dict) else None
    item = next((r for r in rows if isinstance(r, dict) and r.get("slug") == slug), None) \
        if isinstance(rows, list) else None
    if item is None:
        raise ValueError(f"browse.sh lists no skill {slug!r}.")
    detail = _json(http, endpoints, f"{BROWSE_SH}/{slug}")
    url = detail.get("skillMdUrl") if isinstance(detail, dict) else None
    if not (isinstance(url, str) and url.startswith("http")):
        source = item.get("sourceUrl", "")
        url = source if isinstance(source, str) and urlsplit(source).hostname == "raw.githubusercontent.com" else ""
    if not url:
        raise ValueError(f"browse.sh gives no SKILL.md for {slug!r}.")
    files = {"SKILL.md": http.get(endpoints.url(url), timeout=30).body}
    name = item.get("name") or slug.split("/")[-1]
    metadata = {"slug": slug, "hostname": item.get("hostname", ""), "source_url": item.get("sourceUrl", ""),
                "skill_md_url": url}
    return identifier, str(name), files, metadata

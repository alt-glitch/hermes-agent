"""The registries' own search APIs, asked when the Skills index has no answer (`main`'s
tools/skills_hub_search.py `_INDEX_MISS_FALLBACK_IDS`): skills.sh's search endpoint, ClawHub's catalog (walked by
cursor, kept an hour) or its listing API, and LobeHub's agent index. Each answers within the time the caller gives
it: a request never outlives *deadline*, so a slow registry costs at most that budget. Rows are `main`'s:
identifier, name, description, source and trust as its adapters build them (tools/skills_hub_skillssh.py,
skills_hub_clawhub.py, skills_hub_sources.py `LobeHubSource`).
"""

import json
import re
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from pathlib import Path
from urllib.parse import quote

from hermes.core.fs import atomic_write
from hermes.core.units import Seconds
from hermes.tools.knowledge.skills.hub_registries import CLAWHUB, LOBEHUB, clawhub_id
from hermes.tools.knowledge.skills.hub_sources import TRUSTED_REPOS, Offer
from hermes.tools.net import Blocked, Endpoints, Http, HttpError, TooLarge

SKILLS_SH = "https://skills.sh/api/search"
_TTL = 3600   # `main`'s INDEX_CACHE_TTL for the registries' catalogs
_PAGES = 750  # `main`'s rail against a cursor that never ends (200 a page)
_RETRIES = 3  # `main`'s CATALOG_PAGE_RETRIES: a failed page is a hole, not the end
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class Budget:
    """The time a search may still spend: every request's timeout is cut to it."""

    def __init__(self, length: Seconds, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock, self._end = clock, clock() + length

    def left(self) -> float:
        return max(0.0, self._end - self._clock())

    def timeout(self, most: float) -> float:
        return min(most, self.left())


def _json(http: Http, endpoints: Endpoints, url: str, budget: Budget, most: float,
          params: Mapping[str, object] | None = None) -> object:
    """The JSON a GET answers, None on any failure or when no time is left (`main`'s _get_json)."""
    if budget.left() <= 0:
        return None
    try:
        reply = http.get(endpoints.url(url), params=params, timeout=budget.timeout(most), max_bytes=64 * 1024 * 1024)
        return json.loads(reply.body)
    except (Blocked, HttpError, TooLarge, ValueError, OSError):
        return None


def _cached(path: Path) -> object:
    with suppress(OSError, ValueError):
        if time.time() - path.stat().st_mtime <= _TTL:
            return json.loads(path.read_bytes())
    return None


def _keep(path: Path, value: object) -> None:
    with suppress(OSError):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_write(path, json.dumps(value).encode())


def _matches(text: str, *fields: object) -> bool:
    return text in " ".join(" ".join(map(str, f)) if isinstance(f, list | tuple) else str(f) for f in fields).lower()


# --- skills.sh ----------------------------------------------------------------------------------------------


def skills_sh(query: str, limit: int, http: Http, endpoints: Endpoints, budget: Budget) -> list[Offer]:
    """skills.sh's search endpoint (`main`'s SkillsShSource.search for a non-empty query)."""
    data = _json(http, endpoints, SKILLS_SH, budget, 20, {"q": query, "limit": limit})
    items = data.get("skills") if isinstance(data, dict) else None
    found = []
    for item in items[:limit] if isinstance(items, list) else ():
        if not isinstance(item, dict):
            continue
        canonical, repo, path = item.get("id"), item.get("source"), item.get("skillId")
        if not isinstance(canonical, str) or canonical.count("/") < 2:
            if not (isinstance(repo, str) and isinstance(path, str)):
                continue
            canonical = f"{repo}/{path}"
        parts = canonical.split("/", 2)
        if len(parts) < 3:
            continue
        repo, path = f"{parts[0]}/{parts[1]}", parts[2]
        installs = item.get("installs")
        count = f" · {installs:,} installs" if isinstance(installs, int) and not isinstance(installs, bool) else ""
        found.append(Offer(f"skills-sh/{canonical}", str(item.get("name") or path.split("/")[-1]),
                           f"Indexed by skills.sh from {repo}{count}", "", repo, path, source="skills.sh",
                           rated="trusted" if repo.lower() in TRUSTED_REPOS else "community"))
    return found


# --- LobeHub ------------------------------------------------------------------------------------------------


def lobehub(query: str, limit: int, http: Http, endpoints: Endpoints, budget: Budget, cache: Path) -> list[Offer]:
    """LobeHub's agent index, matched on title, description and tags, in index order (`main`'s
    LobeHubSource.search)."""
    index = _cached(cache)
    if index is None and (index := _json(http, endpoints, f"{LOBEHUB}/index.json", budget, 30)) is not None:
        _keep(cache, index)
    agents = index.get("agents", index) if isinstance(index, dict) else index
    found = []
    for agent in agents if isinstance(agents, list) else ():
        if not isinstance(agent, dict):
            continue
        meta = agent.get("meta", agent)
        meta = meta if isinstance(meta, dict) else agent
        tags = meta.get("tags") if isinstance(meta.get("tags"), list) else []
        title = str(meta.get("title", agent.get("identifier", "")))
        if not _matches(query.lower(), title, meta.get("description", ""), tags or ""):
            continue
        identifier = str(agent.get("identifier", title.lower().replace(" ", "-")))
        found.append(Offer(f"lobehub/{identifier}", identifier, str(meta.get("description", ""))[:200], "",
                           source="lobehub", rated="community", tags=tuple(map(str, tags))))
        if len(found) >= limit:
            break
    return found


# --- ClawHub ------------------------------------------------------------------------------------------------


def _terms(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", text.lower()) if t]


def _score(query: str, offer: Offer) -> int:
    """`main`'s _search_score: how well a ClawHub row answers *query* (0: not at all)."""
    query = query.strip().lower()
    if not query:
        return 1
    identifier, name, description = offer.identifier.lower(), offer.name.lower(), offer.description.lower()
    asked, id_terms, name_terms = _terms(query), _terms(identifier), _terms(name)
    flat_id, flat_name = " ".join(id_terms), " ".join(name_terms)
    checks = ((140, query == identifier), (130, query == name), (125, flat_id == query), (120, flat_name == query),
              (95, flat_id.startswith(query)), (90, flat_name.startswith(query)),
              (70, bool(asked) and id_terms[:len(asked)] == asked),
              (65, bool(asked) and name_terms[:len(asked)] == asked),
              (40, query in identifier), (35, query in name), (10, query in description))
    score = sum(points for points, hit in checks if hit)
    return score + sum(15 * (t in id_terms) + 12 * (t in name_terms) + 3 * (t in description) for t in asked)


def _tags(value: object) -> tuple[str, ...]:
    if isinstance(value, list):
        return tuple(map(str, value))
    if isinstance(value, dict):
        return tuple(str(k) for k in value if str(k) != "latest")
    return ()


def _owner(item: Mapping[str, object]) -> str:
    owner = item.get("owner")
    owner = owner.get("handle") if isinstance(owner, dict) else owner
    return owner.strip() if isinstance(owner, str) else ""


def _clawhub_offer(item: object) -> Offer | None:
    """A listing item as `main`'s _item_to_meta reads it (None without a slug)."""
    if not isinstance(item, dict):
        return None
    slug = item.get("slug")
    if not isinstance(slug, str) or not slug:
        return None
    owner = _owner(item)
    return Offer(slug, str(item.get("displayName") or item.get("name") or slug),
                 str(item.get("summary") or item.get("description") or ""), "", source="clawhub", rated="community",
                 tags=_tags(item.get("tags")), metadata={"owner": owner} if owner else {})


def _dedupe(rows: Iterable[Offer]) -> list[Offer]:
    seen: dict[str, Offer] = {}
    for row in rows:
        seen.setdefault((row.identifier or row.name).lower(), row)
    return list(seen.values())


def _inspect(identifier: str, http: Http, endpoints: Endpoints, budget: Budget) -> Offer | None:
    """`main`'s ClawHubSource.inspect: the skill's own page, under `@owner/slug` when an owner is known."""
    parsed = clawhub_id(identifier)
    if parsed is None:
        return None
    slug, owner = parsed
    data = _json(http, endpoints, f"{CLAWHUB}/skills/{quote(slug)}", budget, 15, {"owner": owner} if owner else None)
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("skill"), dict):
        data = {**data["skill"], **{k: v for k, v in data.items() if k != "skill"}}
    found = _owner(data)
    if owner and found and found.lower() != owner.lower():
        return None
    offer = _clawhub_offer({**data, "slug": data.get("slug") or slug})
    owner = owner or found
    if offer is not None and owner:
        return Offer(f"@{owner}/{slug}", offer.name, offer.description, "", source="clawhub", rated="community",
                     tags=offer.tags, metadata={"owner": owner})
    return offer


def _exact(query: str, http: Http, endpoints: Endpoints, budget: Budget) -> Offer | None:
    """The slug a query spells, tried as `main`'s _exact_slug_meta tries it."""
    query = query.strip()
    parsed, asked = clawhub_id(query), _terms(query)
    candidates = [parsed[0]] if parsed else [query] if "/" not in query and _SLUG.fullmatch(query) else []
    if asked:
        base = "-".join(asked)
        if len(asked) >= 2:
            candidates += [f"{base}-{s}" for s in ("agent", "skill", "tool", "assistant", "playbook")]
        candidates.append(base)
    for candidate in dict.fromkeys(candidates):
        if (found := _inspect(candidate, http, endpoints, budget)) is not None:
            return found
    return None


def _finalize(query: str, rows: list[Offer], limit: int, http: Http, endpoints: Endpoints,
              budget: Budget) -> list[Offer]:
    query = query.strip()
    kept = sorted((r for r in rows if _score(query, r) > 0),
                  key=lambda r: (-_score(query, r), r.name.lower(), r.identifier.lower()))
    kept = _dedupe(kept)
    if (exact := _exact(query, http, endpoints, budget)) is not None:
        kept = _dedupe([exact] + [r for r in kept if _score(query, r) >= 20])
    if kept or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", query):
        return kept[:limit]
    return _dedupe(rows)[:limit]


def _catalog(http: Http, endpoints: Endpoints, budget: Budget, cache: Path) -> list[Offer]:
    """Every ClawHub skill, walked 200 a page by cursor; only a complete walk is kept (an hour)."""
    cached = _cached(cache)
    if isinstance(cached, list):
        return [o for o in map(_clawhub_offer, cached) if o is not None]
    items: list[dict[str, object]] = []
    seen: set[str] = set()
    cursor, failures, complete = "", 0, False
    for _ in range(_PAGES):
        if budget.left() <= 0:
            break
        data = _json(http, endpoints, f"{CLAWHUB}/skills", budget, 30,
                     {"limit": 200, "cursor": cursor} if cursor else {"limit": 200})
        if data is None:
            failures += 1
            if failures >= _RETRIES:
                break
            continue
        failures = 0
        page = data.get("items", []) if isinstance(data, dict) else []
        if not isinstance(page, list) or not page:
            complete = True
            break
        for item in page:
            if isinstance(item, dict) and isinstance(item.get("slug"), str) and item["slug"] not in seen:
                seen.add(item["slug"])
                items.append(item)
        cursor = data.get("nextCursor") if isinstance(data, dict) else None
        if not isinstance(cursor, str) or not cursor:
            complete = True
            break
    if complete:
        _keep(cache, items)
    return [o for o in map(_clawhub_offer, items) if o is not None]


def clawhub(query: str, limit: int, http: Http, endpoints: Endpoints, budget: Budget, cache: Path) -> list[Offer]:
    """`main`'s ClawHubSource.search: a two-word query that spells a slug answers with that skill; else the catalog
    scored against the query, else the listing API's answer."""
    query = query.strip()
    if len(_terms(query)) >= 2 and (direct := _exact(query, http, endpoints, budget)) is not None:
        return [direct]
    catalog = _catalog(http, endpoints, budget, cache)
    if catalog and (found := _finalize(query, catalog, limit, http, endpoints, budget)):
        return found
    data = _json(http, endpoints, f"{CLAWHUB}/skills", budget, 15, {"search": query, "limit": limit})
    listed = data.get("items", data) if isinstance(data, dict) else data
    rows = [o for o in map(_clawhub_offer, listed[:limit]) if o is not None] if isinstance(listed, list) else []
    return _finalize(query, rows, limit, http, endpoints, budget)

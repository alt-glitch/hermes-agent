"""Tool Search: deferrable tools leave `tools[]` and are reached through three bridge tools,
tool_search (BM25 over the catalog), tool_describe (schemas) and tool_call (invoke).

The catalog is the surface's own reachable definitions plus the tools that became reachable after
it was built (MCP tools of servers that connected late): `tools[]` never changes, the catalog may
grow. Hosted connector names come from the account's live directory.
Every string here is what the model reads, in the wording it has always been given.
"""

import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, NotRequired, Protocol, TypedDict

from hermes.tools.connectors import bridge, gateway
from hermes.tools.registry.arguments import coerce_value
from hermes.tools.toolsets import CORE_TOOLS, GUI_TOOLSETS

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext

SEARCH, DESCRIBE, CALL = "tool_search", "tool_describe", "tool_call"
NAMES = frozenset({SEARCH, DESCRIBE, CALL})
CHARS_PER_TOKEN = 4.0
SUMMARY_MAX_CHARS = 80
MAX_QUERIES, MAX_DESCRIBE = 7, 10
_SWITCH_WORDS = {"true": "on", "1": "on", "yes": "on", "false": "off", "0": "off", "no": "off"}
_SENTENCE_END = re.compile(r"(?<!\be\.g)(?<!\bi\.e)(?<!\betc)[.!?](?=\s|$)")
_CONNECTIONS_HINT = (
    " Searches also cover the user's connected app accounts, whose tools are hosted and so never listed "
    "here (results named `connectors__<app>__<tool>`); `manage_connections` checks or connects an account "
    "and installs MCP servers.")
_CONNECTORS_NOT_SET_UP = {"status": "not_set_up", "hint": (
    "Hosted connectors are not set up for this user yet. Call manage_connections to connect the app first; that "
    "sets them up. Hosted apps (Gmail, Calendar, Notion and more) are then searchable. If the request is better "
    "served by the tools above, use those instead.")}
_NO_MATCH_HINT = ("This query returned no lexical matches, but the sources above are connected and their tools "
                  "remain available. Retry tool_search with the service name plus a concrete action or object "
                  "before concluding the capability is unavailable.")


class Surface(Protocol):
    """What the bridge reads of a `ToolSurface`."""

    @property
    def reachable(self) -> tuple[Mapping[str, Any], ...]: ...
    @property
    def deferred(self) -> frozenset[str]: ...
    @property
    def names(self) -> frozenset[str]: ...
    @property
    def registered(self) -> frozenset[str]: ...
    @property
    def search(self) -> SearchConfig: ...
    def toolset_of(self, name: str) -> str | None: ...
    def extra(self) -> tuple[Mapping[str, Any], ...]: ...


@dataclass(frozen=True, slots=True)
class SearchConfig:
    """`tools.tool_search`, every field bounded: a config typo must not break the agent."""

    enabled: str = "auto"
    threshold_pct: float = 5.0
    search_default_limit: int = 5
    max_search_limit: int = 25
    listing: str = "auto"
    listing_max_tokens: int = 4000
    defer: frozenset[str] = frozenset()

    @classmethod
    def parse(cls, raw: object) -> SearchConfig:
        if not isinstance(raw, Mapping):
            raw = {"enabled": "off" if raw is False else "auto"}
        ceiling = _bounded(raw.get("max_search_limit"), 25, 1, 50)
        defer = raw.get("defer")
        if not isinstance(defer, list):  # absent or a scalar typo: the curated default, never "defer nothing"
            from hermes.core.config import schema

            default = schema.field(("tools", "tool_search", "defer"))
            defer = list(default.default) if default is not None else []
        return cls(enabled=_switch(raw.get("enabled", "auto")),
                   threshold_pct=max(0.0, min(100.0, _real(raw.get("threshold_pct"), 5.0))),
                   search_default_limit=_bounded(raw.get("search_default_limit"), 5, 1, ceiling),
                   max_search_limit=ceiling, listing=_switch(raw.get("listing", "auto")),
                   listing_max_tokens=_bounded(raw.get("listing_max_tokens"), 4000, 200, 60000),
                   defer=frozenset(str(n).strip() for n in defer if str(n).strip()))

    def listing_budget(self, context_length: int | None) -> int:
        """min(listing_max_tokens, threshold_pct of the context); an unknown context allows 10K."""
        share = int(context_length * (self.threshold_pct / 100.0)) if context_length and context_length > 0 else 10_000
        return max(0, min(self.listing_max_tokens, share))


def _switch(value: object) -> str:
    word = str(value).strip().lower()
    return _SWITCH_WORDS.get(word, word if word in ("auto", "on", "off") else "auto")


def _real(value: object, fallback: float) -> float:
    if not isinstance(value, (str, int, float)):
        return fallback
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return fallback
    return number if math.isfinite(number) else fallback


def _bounded(value: object, fallback: int, lo: int, hi: int) -> int:
    try:
        number = int(value) if isinstance(value, (str, int, float)) else fallback
    except (ValueError, OverflowError):
        number = fallback
    return max(lo, min(hi, number))


def is_deferrable(name: str, toolset: str | None, defer: frozenset[str]) -> bool:
    """Named in `defer`, or neither core nor a session-gated GUI surface (a plugin or MCP tool)."""
    if name in NAMES:
        return False
    if name in defer:
        return True
    if name in CORE_TOOLS or toolset is None:
        return False
    return toolset.startswith("mcp-") or toolset not in GUI_TOOLSETS



def fn_name(definition: Mapping[str, Any]) -> str:
    return (definition.get("function") or {}).get("name", "")


def _source_label(toolset: str | None) -> str:
    return (toolset or "other").removeprefix("mcp-")


# --- the catalog listing in tool_search's description --------------------------------------------


def short_desc(description: str, max_chars: int = SUMMARY_MAX_CHARS) -> str:
    """First sentence, clipped on a word boundary; e.g./i.e./etc. do not end a sentence."""
    text = " ".join((description or "").split())
    end = _SENTENCE_END.search(text)
    text = text[:end.end()] if end else text
    if len(text) <= max_chars:
        return text
    clipped = text[:max_chars]
    clipped = clipped.rsplit(" ", 1)[0] if " " in clipped else clipped
    return clipped.rstrip(",;: ") + "…"


@dataclass(frozen=True, slots=True)
class _Group:
    """The deferred tools of one source, as `(name, first sentence)` in name order."""

    label: str
    tools: tuple[tuple[str, str], ...]

    def render(self, mode: str) -> str:
        """`full` lists names and sentences, `names` only names, `summary` only the count."""
        count = len(self.tools)
        if mode == "summary":
            return f"{self.label} ({count} tools — names not listed; discover via `{SEARCH}`)"
        if mode == "full":
            lines = [f"- {name}: {desc}" if desc else f"- {name}" for name, desc in self.tools]
        else:
            lines = [", ".join(name for name, _ in self.tools)] if count > 1 else [f"- {self.tools[0][0]}"]
        # A one-tool group's heading says nothing its single line does not.
        return "\n".join(lines if count == 1 else [f"{self.label} tools ({count}):", *lines])

    def headless(self, mode: str) -> bool:
        return len(self.tools) == 1 and mode != "summary"


def listing(deferred: Iterable[Mapping[str, Any]], toolset_of: Mapping[str, str],
            max_tokens: int) -> tuple[str | None, str]:
    """The catalog text and its form. Groups are sorted so the bytes are stable; over budget, the
    groups with the longest name lists collapse to a count one at a time (`mixed`, then `groups`)."""
    members: dict[str, list[tuple[str, str]]] = {}
    for definition in deferred:
        if name := fn_name(definition):
            members.setdefault(_source_label(toolset_of.get(name)), []).append(
                (name, short_desc(definition["function"].get("description", ""))))
    groups = [_Group(label, tuple(sorted(tools))) for label, tools in sorted(members.items())]
    if not groups:
        return None, "none"
    for mode in ("full", "names"):
        if (text := _fit(groups, {g.label: mode for g in groups}, max_tokens)) is not None:
            return text, mode
    collapsed: set[str] = set()
    for group in sorted(groups, key=lambda g: (-len(g.render("names")), g.label)):
        collapsed.add(group.label)
        for rest in ("full", "names"):
            modes = {g.label: "summary" if g.label in collapsed else rest for g in groups}
            if (text := _fit(groups, modes, max_tokens)) is not None:
                return text, "groups" if len(collapsed) == len(groups) else "mixed"
    return None, "none"


def _fit(groups: list[_Group], modes: Mapping[str, str], max_tokens: int) -> str | None:
    """The listing in *modes* when it fits. Headless one-tool lines come first: placed between
    groups they would read as members of the group above."""
    first = [g.render(modes[g.label]) for g in groups if g.headless(modes[g.label])]
    rest = [g.render(modes[g.label]) for g in groups if not g.headless(modes[g.label])]
    text = "\n".join([f"Deferred tool catalog (call schemas via `{DESCRIBE}`, invoke via `{CALL}`):", *first, *rest])
    return text if math.ceil(len(text) / CHARS_PER_TOKEN) <= max_tokens else None


def _search_description(count: int, text: str | None, form: str, connections: bool) -> str:
    lead = (f"Search {count} additional tools that are loaded on demand. " if count
            else "Search remote connector tools (email, calendars, issue trackers, and more). " if connections
            else "Search tools that are not in your tool list, such as ones that became available during this "
                 "session. ")
    desc = (lead + "Send one keyword query per capability you need; returns matching tool names and descriptions. "
            f"Then `{DESCRIBE}` loads schemas and `{CALL}` invokes. Tools already in your tool list need no search."
            + (_CONNECTIONS_HINT if connections else ""))
    if not text:
        return desc
    if form == "groups":
        return desc + (
            "\n\nThe servers below are connected and their tools ARE available through this bridge. For any "
            "request in these domains, search here FIRST — do not claim the capability is unavailable and do not "
            "substitute a generic tool (terminal/browser) without searching.\n\n" + text)
    desc += ("\n\nEvery tool listed below exists: never call it unavailable, and go straight to "
             f"`{DESCRIBE}` when you see the exact name.")
    if form == "mixed":
        desc += (" For servers marked 'names not listed', the tools exist too — find them with "
                 f"`{SEARCH}` before concluding anything is missing.")
    return desc + "\n\n" + text


def schemas(count: int, text: str | None, form: str, connections: bool) -> list[dict[str, Any]]:
    """The three bridge definitions, kept short: every byte is paid on every turn."""
    names = {"type": "array", "items": {"type": "string"}, "description": (
        "Exact tool names (as returned by tool_search). A single string is accepted and treated as one name.")}
    call = {"type": "object", "properties": {
        "name": {"type": "string", "description": "Exact tool name to invoke."},
        "arguments": {"type": "object", "description": "Arguments matching the tool schema."}},
        "required": ["name", "arguments"]}
    return [
        _definition(SEARCH, _search_description(count, text, form, connections), {
            "queries": {"type": "array", "items": {"type": "string"}, "description": (
                "One query per capability: service + action + object keywords (e.g. ['gmail send email', "
                "'github create issue']), never a question; every word must match tool text. Searched in parallel.")},
            "limit": {"type": "integer", "description": "Max matches per query (default 5)."}}, ["queries"]),
        _definition(DESCRIBE, f"Load the full JSON schemas for tools returned by `{SEARCH}`. Required before "
                    f"`{CALL}` if a tool's parameters are unknown. Batch every schema you need into one call.",
                    {"names": names}, ["names"]),
        _definition(CALL, "Invoke deferred tools: `calls` is an array of {name, arguments}, one entry per invocation "
                    "(batch independent calls; results come back in order). Arguments match the schema from "
                    f"`{DESCRIBE}`; approvals and hooks apply as usual.",
                    {"calls": {"type": "array", "items": call,
                               "description": "One or more independent deferred tool invocations."}}, ["calls"]),
    ]


def _definition(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required}}}


# --- the catalog and its search -------------------------------------------------------------------


class Match(TypedDict):
    source: Literal["mcp", "plugin", "connectors"]
    source_name: str
    description: str
    required: list[str]


class Source(TypedDict):
    name: str
    tool_count: int


class SearchResult(TypedDict):
    query: str
    matches: list[str]
    available_sources: NotRequired[list[Source]]
    hint: NotRequired[str]


@dataclass(frozen=True, slots=True)
class Entry:
    name: str
    description: str
    definition: Mapping[str, Any]
    source_name: str
    tokens: tuple[str, ...]

    @classmethod
    def of(cls, definition: Mapping[str, Any], toolset: str | None) -> Entry:
        """Indexed on the name's words, the source (unless the name already says it), the
        description and the parameter names."""
        function = definition["function"]
        name, description = function["name"], function.get("description", "") or ""
        words = re.sub(r"[_.:-]", " ", name.removeprefix("mcp__"))
        source = _source_label(toolset) if toolset else ""
        source = source if source and source not in words.split() else ""
        params = " ".join(((function.get("parameters") or {}).get("properties") or {}).keys())
        return cls(name, description, definition, toolset or "",
                   tuple(_stems(f"{words} {source} {description} {params}")))

    def record(self) -> Match:
        """What tool_search tells about a match: enough to call it if the arguments are obvious."""
        required = (self.definition.get("function") or {}).get("parameters", {}).get("required")
        required = required if isinstance(required, list) else []
        return {"source": "mcp" if self.source_name.startswith("mcp-") else "plugin", "source_name": self.source_name,
                "description": self.description if len(self.description) <= 500 else self.description[:500] + "…",
                "required": [r[:64] for r in required if isinstance(r, str)][:32]}


def _stems(text: str) -> list[str]:
    """Lowercase alphanumeric tokens, Snowball-stemmed, so "issues" matches `create_issue`."""
    if not text:
        return []
    import snowballstemmer

    stemmer = snowballstemmer.stemmer("english")  # stateful: one per call, never shared across threads
    return [stemmer.stemWord(token.lower()) for token in re.findall(r"[A-Za-z0-9]+", text)]


def catalog(surface: Surface) -> list[Entry]:
    """What the bridge reaches: the deferred tools, any reachable tool the pinned list lacks, and the
    tools that became reachable after the surface was built."""
    return [Entry.of(d, surface.toolset_of(name)) for d in (*surface.reachable, *surface.extra())
            if (name := fn_name(d)) not in NAMES and (name in surface.deferred or name not in surface.names)]


class _Index:
    """BM25 (k1 1.5, b 0.75) over a catalog."""

    def __init__(self, entries: list[Entry]) -> None:
        self.entries = entries
        self.size = len(entries)
        self.mean_length = sum(len(e.tokens) for e in entries) / max(self.size, 1)
        self.doc_freq = Counter(token for e in entries for token in set(e.tokens))

    def idf(self, token: str) -> float:
        df = self.doc_freq.get(token, 0)
        return math.log(1 + (self.size - df + 0.5) / (df + 0.5))

    def score(self, query: list[str], doc: tuple[str, ...]) -> float:
        k1, b, total, tf = 1.5, 0.75, 0.0, Counter(doc)
        for q in query:
            if self.doc_freq.get(q, 0) and tf.get(q, 0):
                total += self.idf(q) * tf[q] * (k1 + 1) / (
                    tf[q] + k1 * (1 - b + b * len(doc) / max(self.mean_length, 1.0)))
        return total

    def search(self, query: str, limit: int) -> list[Entry]:
        """Top entries, admitted by the query's rarest token (a document without the word that names
        the intent answers another question) and, for a long query, half its answerable terms. An
        exact name always comes first."""
        tokens = _stems(query) if self.entries and limit > 0 else []
        if not tokens:
            return []
        gate = max(tokens, key=self.idf)
        answerable = {t for t in tokens if self.doc_freq.get(t, 0) > 0}
        need = 1 if len(answerable) < 4 else math.ceil(len(answerable) * 0.5)
        exact = query.strip().lower()
        scored: list[tuple[float, Entry]] = []
        for entry in self.entries:
            have = set(entry.tokens)
            if entry.name.lower() == exact:
                scored.append((math.inf, entry))
            elif gate in have and sum(1 for t in answerable if t in have) >= need:
                scored.append((self.score(tokens, entry.tokens), entry))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [entry for _, entry in scored[:limit]]


def search(entries: list[Entry], query: str, limit: int) -> list[Entry]:
    return _Index(entries).search(query, limit)


# --- tool_search and tool_describe ----------------------------------------------------------------


def _error(message: str, **extra: object) -> str:
    return json.dumps({"error": message, **extra}, ensure_ascii=False)


def _names_arg(args: Mapping[str, object], key: str, *, unique: bool, most: int, retry: str) -> list[str] | str:
    """A list-of-strings argument, or the error to answer; a bare string (a common slip) is one item."""
    raw = args.get(key)
    raw = [raw] if isinstance(raw, str) else raw
    if not isinstance(raw, list):
        return _error(f"{key} is required and must be an array of strings")
    items: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if text and not (unique and text in items):
            items.append(text)
    if not items:
        return _error(f"{key} is required and must contain at least one non-empty string")
    if len(items) > most:
        return _error(f"too many {key}: {len(items)} > max {most}. {retry}")
    return items


def tool_search(args: Mapping[str, object], surface: Surface, ctx: ToolContext | None = None) -> str:
    queries = _names_arg(args, "queries", unique=False, most=MAX_QUERIES,
                         retry="Retry with fewer, more targeted queries.")
    if isinstance(queries, str):
        return queries
    config = surface.search
    raw = args.get("limit")
    limit = config.search_default_limit if raw is None else _bounded(raw, config.search_default_limit, 1,
                                                                     config.max_search_limit)
    index = _Index(catalog(surface))
    counts = Counter(_source_label(e.source_name) for e in index.entries)
    sources: list[Source] = [{"name": name, "tool_count": counts[name]} for name in sorted(counts)]
    results: list[SearchResult] = []
    tools: dict[str, Match] = {}
    for query in queries:
        hits = index.search(query, limit)
        for hit in hits:
            tools.setdefault(hit.name, hit.record())
        result: SearchResult = {"query": query, "matches": [h.name for h in hits]}
        if not hits and sources:
            result["available_sources"] = sources
            result["hint"] = _NO_MATCH_HINT
        results.append(result)
    payload: dict[str, object] = {"queries": queries, "total_available": len(index.entries), "results": results,
                               "tools": tools}
    if hosts_connectors(surface) and (ctx is None or gateway.enabled(ctx)):
        if ctx is None or not gateway.available(ctx):
            payload["connectors"] = _CONNECTORS_NOT_SET_UP
        else:
            try:
                groups = bridge.search(gateway.Client.open(ctx), queries)
            except gateway.Failure as exc:
                payload["connectors"] = {"status": "unavailable", "reason": exc.code, "hint": str(exc)}
            else:
                extra: set[str] = set()
                for result, group in zip(results, groups, strict=True):
                    for tool in group[:limit]:
                        required = tool.parameters.get("required")
                        tools[tool.name] = {"source": "connectors", "source_name": tool.connector,
                                            "description": tool.description[:500],
                                            "required": [s for s in required if isinstance(s, str)]
                                            if isinstance(required, list) else []}
                        result["matches"].append(tool.name)
                        result.pop("hint", None)
                        result.pop("available_sources", None)
                        extra.add(tool.name)
                payload["total_available"] = len(index.entries) + len(extra)
    return json.dumps(payload, ensure_ascii=False)


def tool_describe(args: Mapping[str, object], surface: Surface, ctx: ToolContext | None = None) -> str:
    names = _names_arg(args, "names", unique=True, most=MAX_DESCRIBE, retry="Retry with fewer names per call.")
    if isinstance(names, str):
        return names
    served = {e.name: e.definition["function"] for e in catalog(surface)}
    tools: dict[str, Any] = {}
    not_found: list[str] = []
    errors: dict[str, str] = {}
    hosted = [n for n in names if n.startswith(bridge.PREFIX)]
    if hosted and ctx is not None and hosts_connectors(surface) and gateway.available(ctx):
        try:
            found = bridge.describe(gateway.Client.open(ctx), hosted)
        except gateway.Failure as exc:
            errors.update(dict.fromkeys(hosted, str(exc)))
        else:
            served.update({name: tool.function for name, tool in found.items()})
    for name in names:
        if (function := served.get(name)) is not None:
            tools[name] = {"description": function.get("description", ""), "parameters": function.get("parameters", {})}
        elif missing := _core_missing(name, surface):
            errors[name] = missing
        elif name in surface.registered and not _deferrable(name, surface):
            errors[name] = _misdirected(name, surface)
        else:
            not_found.append(name)
    result: dict[str, object] = {"tools": tools}
    if not_found:
        result |= {"not_found": not_found,
                   "hint": "Names in not_found are not currently available. Re-run tool_search to refresh."}
    if errors:
        result["errors"] = errors
    return json.dumps(result, ensure_ascii=False)


# --- why a name is out of the bridge's reach ------------------------------------------------------


def _session_names(surface: Surface) -> frozenset[str]:
    return frozenset(fn_name(d) for d in surface.reachable)


def hosts_connectors(surface: Surface) -> bool:
    return "manage_connections" in _session_names(surface)


def _deferrable(name: str, surface: Surface) -> bool:
    return is_deferrable(name, surface.toolset_of(name), surface.search.defer)


def _not_here(name: str) -> str:
    return (f"'{name}' is not available in this execution context. "
            "Don't retry it — state the assumption and proceed with the work.")


def _gui_only(name: str, surface: Surface) -> str | None:
    """A GUI-surface tool outside a desktop session: no search can satisfy it, so say why."""
    if surface.toolset_of(name) in GUI_TOOLSETS:
        return (f"'{name}' needs a desktop-app session with a GUI surface (preview/terminal panes). "
                "This session has none: use it only from the Hermes desktop app, not via tool_search.")
    return None


def _core_missing(name: str, surface: Surface) -> str | None:
    """A core tool this session lacks, deferred or not: tool_search cannot surface it here."""
    if name in _session_names(surface) or name not in CORE_TOOLS or name not in surface.registered:
        return None
    return _gui_only(name, surface) or _not_here(name)


def _misdirected(name: str, surface: Surface) -> str:
    """A name the bridge never serves. The two usual mistakes need opposite corrections: a listed
    tool is called directly; an unknown name is typically a deferred tool cited by its suffix."""
    if name in CORE_TOOLS or name in surface.registered:
        if name not in _session_names(surface):
            return _not_here(name)
        return f"'{name}' is a directly-listed tool, not a deferred one. Call it directly instead of via tool_call."
    candidates = sorted(n for n in surface.registered if n.endswith(f"__{name}"))
    hint = (f" Did you mean {', '.join(repr(c) for c in candidates)}?" if candidates
            else " Use tool_search to find the exact name.")
    return (f"'{name}' is not a known tool name. Deferred tools must be invoked through tool_call by the exact "
            f"name tool_search returns (e.g. mcp__<server>__{{tool}}).{hint}")


# --- tool_call ------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Call:
    name: str
    arguments: dict[str, Any]


def resolve_call(
    args: Mapping[str, object], surface: Surface,
) -> tuple[str, dict[str, Any]] | list[_Call] | str:
    """The tool a tool_call names and its arguments, or the error text to answer instead."""
    calls = _parse_calls(args)
    if isinstance(calls, str):
        return _error(calls)
    if all(call.name.startswith(bridge.PREFIX) for call in calls) and hosts_connectors(surface):
        if len(calls) > bridge.LIMIT:
            return _error(f"At most {bridge.LIMIT} connector tools may be called together.")
        return calls
    if len(calls) > 1:
        return _error(_one_at_a_time(calls))
    name, arguments = calls[0].name, calls[0].arguments
    if name in {e.name for e in catalog(surface)}:
        return name, arguments
    if missing := _core_missing(name, surface):
        return _error(missing)
    if not _deferrable(name, surface):
        return _error(_misdirected(name, surface))
    return _error(_gui_only(name, surface) or (
        _not_here(name) if name in CORE_TOOLS and name in surface.registered
        else f"'{name}' is not available in this session. Use tool_search to find tools you can call."))


def invoked_name(name: str, arguments: str) -> str:
    """The local producer of a recorded tool result, including a deferred call.

    Multi-call batches can only run hosted tools. Malformed invocations have no local producer.
    """
    if name != CALL:
        return name
    try:
        args = json.loads(arguments, strict=False)
    except ValueError:
        return name
    if not isinstance(args, dict):
        return name
    calls = _parse_calls(args)
    return calls[0].name if isinstance(calls, list) and len(calls) == 1 else name


def _parse_calls(args: Mapping[str, object]) -> list[_Call] | str:
    """`{"calls": [{name, arguments}]}`; also the single `{name, arguments}` shape and a JSON-string
    `calls`, both of which models send."""
    raw = args.get("calls")
    if raw is None:
        if not str(args.get("name") or "").strip():
            return "tool_call requires 'calls' (an array of {name, arguments})"
        raw = [{"name": args.get("name"), "arguments": args.get("arguments")}]
    if isinstance(raw, str):
        try:
            raw = json.loads(raw, strict=False)  # models leave literal newlines inside long strings
        except json.JSONDecodeError as e:
            return f"tool_call 'calls' is not valid JSON: {e}"
    raw = [raw] if isinstance(raw, dict) else raw
    if not isinstance(raw, list) or not raw:
        return "tool_call 'calls' must be a non-empty array of {name, arguments}"
    calls: list[_Call] = []
    for i, item in enumerate(raw):
        call = _parse_call(i, item)
        if isinstance(call, str):
            return call
        calls.append(call)
    return calls


def _parse_call(i: int, item: Any) -> _Call | str:
    if not isinstance(item, dict):
        return f"tool_call calls[{i}] must be an object with 'name' and 'arguments'"
    name = str(item.get("name") or "").strip()
    if not name:
        return f"tool_call calls[{i}] requires a 'name'"
    if name in NAMES:
        return f"tool_call cannot invoke '{name}' (it is itself a bridge tool)"
    arguments = item.get("arguments")
    if arguments is None or (isinstance(arguments, str) and not arguments.strip()):
        arguments = {}  # how some gateways spell "no arguments" for a parameterless tool
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments, strict=False)
        except json.JSONDecodeError as e:
            return f"tool_call calls[{i}].arguments is not valid JSON: {e}"
    if not isinstance(arguments, dict):
        return f"tool_call calls[{i}].arguments must be an object"
    return _Call(name, arguments)


def _one_at_a_time(calls: list[_Call]) -> str:
    """Restate the valid shape with the caller's own first entry: small models re-send an identical
    batch when told only the constraint."""
    first = calls[0]
    arguments = json.dumps(first.arguments, ensure_ascii=False, separators=(",", ":"))
    arguments = "{...}" if len(arguments) > 1500 else arguments
    retry = f'{{"calls":[{{"name":{json.dumps(first.name, ensure_ascii=False)},"arguments":{arguments}}}]}}'
    rest = (f" then issue the remaining {len(calls) - 1} call(s) as separate tool_call invocations"
            if len(calls) > 1 else "")
    return (f"tool_call takes exactly one entry for local tools; you sent {len(calls)}. Retry with only: {retry}"
            f"{rest}. Only connectors__ names may be batched together.")


# --- argument validation for a blind call ---------------------------------------------------------


def validate(name: str, args: dict[str, Any], served: Mapping[str, Any], own: Any,
             rules: Mapping[str, object] | None = None) -> str | None:
    """A deferred tool is called blind (its schema unseen), so its arguments are checked here against
    the schema tool_describe serves, with the *rules* it could not carry (a root `oneOf`) put back:
    required names first, then JSON Schema on the coerced copy. *own* is a built-in's registered
    parameters, whose upper bounds its handler clamps (None: nothing is waived)."""
    params = dict(rules) if rules is not None else served.get("parameters")
    if not isinstance(params, dict):
        return None
    hint = "Retry tool_call with 'arguments' matching the parameters schema above."
    required = params.get("required")
    missing = [r for r in required if isinstance(r, str) and r not in args] if isinstance(required, list) else []
    if missing:
        return _error(f"tool_call to '{name}' is missing required argument(s): {', '.join(missing)}. "
                      "The tool was NOT invoked.", path="arguments", constraint="required", parameters=params,
                      hint=hint)
    from jsonschema.exceptions import SchemaError, best_match
    from jsonschema.validators import validator_for
    from referencing.exceptions import Unresolvable

    try:
        schema = _honour_nullable(params)
        validator = validator_for(schema)
        validator.check_schema(schema)
        errors = (e for e in validator(schema).iter_errors(coerce_value(dict(args), own or params))
                  if not _handler_enforces(e, own))
        error = best_match(errors)
    except (SchemaError, Unresolvable, RecursionError, TypeError, ValueError, re.error):
        return _error(f"Cannot validate the parameters for '{name}'. The tool was NOT invoked.",
                      path="arguments", constraint="schema")
    if error is None:
        return None
    path, constraint = _location(error.absolute_path), str(error.validator or "schema")
    detail = re.sub(r"\s+", " ", str(error.message)).strip()
    detail = detail[:597] + "..." if len(detail) > 600 else detail
    return _error(f"tool_call to '{name}' failed argument validation at {path} ({constraint}): {detail}. "
                  "The tool was NOT invoked.", path=path, constraint=constraint, parameters=params, hint=hint)


def _honour_nullable(node: Any) -> Any:
    """A JSON Schema copy in which OpenAPI `nullable: true` admits null, as coercion already does."""
    if isinstance(node, list):
        return [_honour_nullable(item) for item in node]
    if not isinstance(node, dict):
        return node
    literal = ("const", "default", "enum", "example", "examples")
    out = {k: (v if k in literal else _honour_nullable(v)) for k, v in node.items() if k != "nullable"}
    if node.get("nullable") is not True:
        return out
    kind = out.get("type")
    kind = [kind] if isinstance(kind, str) else kind
    if isinstance(kind, list):
        out["type"] = kind if "null" in kind else [*kind, "null"]
        return out
    return {"anyOf": [out, {"type": "null"}]}


def _location(parts: Iterable[Any]) -> str:
    """Where in the arguments an error points, as `arguments.items[0]["odd key"]`."""
    return "arguments" + "".join(_step(part) for part in parts)


def _step(part: Any) -> str:
    if isinstance(part, int):
        return f"[{part}]"
    if isinstance(part, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", part):
        return f".{part}"
    return f"[{json.dumps(part, ensure_ascii=False)}]"


def _handler_enforces(error: Any, own: Any) -> bool:
    """A number over its maximum, or a list over a length limit, that the tool's own schema states:
    a direct call reaches the handler, which cuts or refuses it, so a bridged call must too."""
    upper_bound = error.validator in ("maximum", "exclusiveMaximum") or (
        error.validator == "maxItems" and error.schema.get("minItems") != error.schema.get("maxItems"))
    return upper_bound and _lookup(own, error.absolute_schema_path) == error.validator_value


_ABSENT = object()


def _lookup(node: Any, path: Iterable[Any]) -> Any:
    """The value at *path* inside nested dicts and lists, `_ABSENT` when the path leaves them."""
    for part in path:
        in_dict = isinstance(node, dict) and part in node
        in_list = isinstance(node, list) and isinstance(part, int) and 0 <= part < len(node)
        if not (in_dict or in_list):
            return _ABSENT
        node = node[part]
    return node

"""Tool Search: deferrable tools leave `tools[]` and are reached through tool_search (BM25 over the
catalog), tool_describe (schemas) and tool_call (invoke).

The catalog is the surface's own reachable definitions, so it is as stable as the pinned surface.
Ported from the old `tools/deferral.py` and `tools/tool_search_catalog.py` for local tools;
connector (`connectors__*`) search, MCP servers and parked tools are not part of this build.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from hermes_agent.tools import registry

SEARCH, DESCRIBE, CALL = "tool_search", "tool_describe", "tool_call"
NAMES = frozenset({SEARCH, DESCRIBE, CALL})
CHARS_PER_TOKEN = 4.0
SUMMARY_MAX_CHARS = 80
MAX_QUERIES, MAX_DESCRIBE = 7, 10
_TRI_STATE = {"true": "on", "1": "on", "yes": "on", "false": "off", "0": "off", "no": "off"}
_TOKEN = re.compile(r"[A-Za-z0-9]+")
_SENTENCE_END = re.compile(r"(?<!\be\.g)(?<!\bi\.e)(?<!\betc)[.!?](?=\s|$)")
_CONNECTIONS_HINT = (
    " Searches also cover the user's connected app accounts, whose tools are hosted and so never listed "
    "here (results named `connectors__<app>__<tool>`); `manage_connections` checks or connects an account "
    "and installs MCP servers.")


def _tri_state(value: Any) -> str:
    text = str(value).strip().lower()
    return _TRI_STATE.get(text, text if text in ("auto", "on", "off") else "auto")


def _clamped(value: Any, fallback: int, lo: int, hi: int) -> int:
    try:
        value = int(value)
    except (TypeError, ValueError):
        value = fallback
    return max(lo, min(hi, value))


def _float(value: Any, fallback: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return fallback


@dataclass(frozen=True, slots=True)
class SearchConfig:
    """`tools.tool_search`, every field clamped: a config typo must not break the agent."""

    enabled: str = "auto"
    threshold_pct: float = 5.0
    search_default_limit: int = 5
    max_search_limit: int = 25
    listing: str = "auto"
    listing_max_tokens: int = 4000
    defer: frozenset[str] = frozenset()

    @classmethod
    def parse(cls, raw: Any) -> SearchConfig:
        if not isinstance(raw, Mapping):
            raw = {"enabled": "off" if raw is False else "auto"}
        top = _clamped(raw.get("max_search_limit"), 25, 1, 50)
        defer = raw.get("defer")
        if not isinstance(defer, list):  # absent or a scalar typo: the curated default, never "defer nothing"
            from hermes_core.config import schema

            default = schema.field(("tools", "tool_search", "defer"))
            defer = list(default.default) if default is not None else []
        return cls(
            enabled=_tri_state(raw.get("enabled", "auto")),
            threshold_pct=max(0.0, min(100.0, _float(raw.get("threshold_pct"), 5.0))),
            search_default_limit=_clamped(raw.get("search_default_limit"), 5, 1, top), max_search_limit=top,
            listing=_tri_state(raw.get("listing", "auto")),
            listing_max_tokens=_clamped(raw.get("listing_max_tokens"), 4000, 200, 60000),
            defer=frozenset(str(n).strip() for n in defer if str(n).strip()))

    def listing_budget(self, context_length: int | None) -> int:
        """min(listing_max_tokens, threshold_pct of the context); unknown context uses a 10K leg."""
        pct = int(context_length * (self.threshold_pct / 100.0)) if context_length and context_length > 0 else 10_000
        return max(0, min(self.listing_max_tokens, pct))


def is_deferrable(name: str, toolset: str | None, defer: frozenset[str]) -> bool:
    """Named in `defer`, or neither core nor a session-gated GUI surface (a plugin or MCP tool)."""
    if name in NAMES:
        return False
    if name in defer:
        return True
    if name in registry.CORE_TOOLS or toolset is None:
        return False
    gated = registry.CLIENT_SURFACE_TOOLSETS | registry.SESSION_PLATFORM_TOOLSETS.keys()
    return toolset.startswith("mcp-") or toolset not in gated


def fn_name(definition: Mapping[str, Any]) -> str:
    return (definition.get("function") or {}).get("name", "")


# --- the listing embedded in tool_search ----------------------------------------------------------


def short_desc(description: str, max_chars: int = SUMMARY_MAX_CHARS) -> str:
    """First sentence, clipped on a word boundary; e.g./i.e./etc. do not end a sentence."""
    text = " ".join((description or "").split())
    match = _SENTENCE_END.search(text)
    text = text[:match.end()] if match else text
    if len(text) <= max_chars:
        return text
    clipped = text[:max_chars]
    clipped = clipped.rsplit(" ", 1)[0] if " " in clipped else clipped
    return clipped.rstrip(",;: ") + "…"


def _label(toolset: str | None) -> str:
    return (toolset or "other").removeprefix("mcp-")


def _render_group(label: str, tools: list[tuple[str, str]], mode: str) -> str:
    if mode == "summary":
        return f"{label} ({len(tools)} tools — names not listed; discover via `{SEARCH}`)"
    if mode == "full":
        lines = [f"- {name}: {desc}" if desc else f"- {name}" for name, desc in tools]
    else:
        lines = [", ".join(name for name, _ in tools)] if len(tools) > 1 else [f"- {tools[0][0]}"]
    # A one-tool group's heading says nothing its single line does not.
    return "\n".join(lines if len(tools) == 1 else [f"{label} tools ({len(tools)}):", *lines])


def listing(deferred: Iterable[Mapping[str, Any]], toolset_of: Mapping[str, str],
            max_tokens: int) -> tuple[str | None, str]:
    """`- name: first sentence` lines grouped per source, sorted so the bytes are stable. Degrades
    per group, largest first, when over budget: full, names only, then summarized groups."""
    groups: dict[str, list[tuple[str, str]]] = {}
    for definition in deferred:
        if name := fn_name(definition):
            fn = definition["function"]
            groups.setdefault(_label(toolset_of.get(name)), []).append((name, short_desc(fn.get("description", ""))))
    if not groups:
        return None, "none"
    groups = {label: sorted(tools) for label, tools in groups.items()}
    header = f"Deferred tool catalog (call schemas via `{DESCRIBE}`, invoke via `{CALL}`):"

    def fits(modes: dict[str, str]) -> str | None:
        # Headless one-tool lines go first: between groups they would read as members of the one above.
        singles = [_render_group(lbl, groups[lbl], modes[lbl]) for lbl in sorted(groups)
                   if len(groups[lbl]) == 1 and modes[lbl] != "summary"]
        blocks = [_render_group(lbl, groups[lbl], modes[lbl]) for lbl in sorted(groups)
                  if len(groups[lbl]) > 1 or modes[lbl] == "summary"]
        text = "\n".join([header, *singles, *blocks])
        return text if math.ceil(len(text) / CHARS_PER_TOKEN) <= max_tokens else None

    for mode in ("full", "names"):
        if (text := fits(dict.fromkeys(groups, mode))) is not None:
            return text, mode
    summarized: set[str] = set()
    for lbl in sorted(groups, key=lambda g: (-len(_render_group(g, groups[g], "names")), g)):
        summarized.add(lbl)
        for rest in ("full", "names"):
            if (text := fits({g: "summary" if g in summarized else rest for g in groups})) is not None:
                return text, "groups" if len(summarized) == len(groups) else "mixed"
    return None, "none"


def _search_description(count: int, text: str | None, form: str, connections: bool) -> str:
    lead = (f"Search {count} additional tools that are loaded on demand. " if count
            else "Search remote connector tools (email, calendars, issue trackers, and more). " if connections
            else "Search tools that are not in your tool list, such as ones that became available during this session. ")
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


def _schema(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required}}}


def schemas(count: int, text: str | None, form: str, connections: bool) -> list[dict[str, Any]]:
    """The three bridge definitions, kept short: every byte is paid on every turn."""
    names = {"type": "array", "items": {"type": "string"}, "description": (
        "Exact tool names (as returned by tool_search). A single string is accepted and treated as one name.")}
    call = {"type": "object", "properties": {
        "name": {"type": "string", "description": "Exact tool name to invoke."},
        "arguments": {"type": "object", "description": "Arguments matching the tool schema."}},
        "required": ["name", "arguments"]}
    return [
        _schema(SEARCH, _search_description(count, text, form, connections), {
            "queries": {"type": "array", "items": {"type": "string"}, "description": (
                "One query per capability: service + action + object keywords (e.g. ['gmail send email', "
                "'github create issue']), never a question; every word must match tool text. Searched in parallel.")},
            "limit": {"type": "integer", "description": "Max matches per query (default 5)."}}, ["queries"]),
        _schema(DESCRIBE, f"Load the full JSON schemas for tools returned by `{SEARCH}`. Required before "
                f"`{CALL}` if a tool's parameters are unknown. Batch every schema you need into one call.",
                {"names": names}, ["names"]),
        _schema(CALL, "Invoke deferred tools: `calls` is an array of {name, arguments}, one entry per invocation "
                "(batch independent calls; results come back in order). Arguments match the schema from "
                f"`{DESCRIBE}`; approvals and hooks apply as usual.",
                {"calls": {"type": "array", "items": call,
                           "description": "One or more independent deferred tool invocations."}}, ["calls"]),
    ]


# --- the three bridge calls -----------------------------------------------------------------------


def _error(message: str, **extra: Any) -> str:
    return json.dumps({"error": message, **extra}, ensure_ascii=False)


def _string_list(args: Mapping[str, Any], key: str, *, dedupe: bool, max_items: int,
                 retry: str) -> tuple[list[str] | None, str | None]:
    """A list-of-strings argument; a bare string (a common slip) is a one-item list."""
    raw = args.get(key)
    raw = [raw] if isinstance(raw, str) else raw
    if not isinstance(raw, list):
        return None, _error(f"{key} is required and must be an array of strings")
    out: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if text and (not dedupe or text not in out):
            out.append(text)
    if not out:
        return None, _error(f"{key} is required and must contain at least one non-empty string")
    if len(out) > max_items:
        return None, _error(f"too many {key}: {len(out)} > max {max_items}. {retry}")
    return out, None


@dataclass(frozen=True, slots=True)
class Entry:
    name: str
    description: str
    definition: Mapping[str, Any]
    source_name: str
    tokens: tuple[str, ...]


def _tokenize(text: str) -> list[str]:
    """Lowercase alphanumeric tokens, Snowball-stemmed, so "issues" matches `create_issue`."""
    import snowballstemmer

    stemmer = snowballstemmer.stemmer("english")  # stateful: one per call, never shared across threads
    return [stemmer.stemWord(token.lower()) for token in _TOKEN.findall(text)] if text else []


def _entry(definition: Mapping[str, Any], toolset: str | None) -> Entry:
    fn = definition["function"]
    name = fn["name"]
    words = re.sub(r"[_.:-]", " ", name.removeprefix("mcp__"))
    label = _label(toolset) if toolset else ""
    extra = label if label and label not in words.split() else ""
    params = " ".join(((fn.get("parameters") or {}).get("properties") or {}).keys())
    text = f"{words} {extra} {fn.get('description', '') or ''} {params}"
    return Entry(name, fn.get("description", "") or "", definition, toolset or "", tuple(_tokenize(text)))


def catalog(surface: Any) -> list[Entry]:
    """What the bridge reaches: the deferred tools, and any reachable tool the pinned list lacks."""
    return [_entry(d, surface.toolset_of(fn_name(d))) for d in surface.reachable
            if fn_name(d) not in NAMES and (fn_name(d) in surface.deferred or fn_name(d) not in surface.names)]


def _idf(token: str, doc_freq: Mapping[str, int], n: int) -> float:
    df = doc_freq.get(token, 0)
    return math.log(1 + (n - df + 0.5) / (df + 0.5))


def _bm25(query: list[str], doc: tuple[str, ...], avg_dl: float, doc_freq: Mapping[str, int], n: int) -> float:
    k1, b, score, tf = 1.5, 0.75, 0.0, Counter(doc)
    for q in query:
        if doc_freq.get(q, 0) and tf.get(q, 0):
            score += _idf(q, doc_freq, n) * tf[q] * (k1 + 1) / (tf[q] + k1 * (1 - b + b * len(doc) / max(avg_dl, 1.0)))
    return score


def search(entries: list[Entry], query: str, limit: int) -> list[Entry]:
    """Top entries by BM25, admitted by the query's rarest token (a document without the word that names
    the intent answered another question) and, for long queries, half the answerable terms."""
    tokens = _tokenize(query) if entries and limit > 0 else []
    if not tokens:
        return []
    n, avg_dl = len(entries), sum(len(e.tokens) for e in entries) / max(len(entries), 1)
    doc_freq = Counter(tok for e in entries for tok in set(e.tokens))
    gate = max(tokens, key=lambda t: _idf(t, doc_freq, n))
    answerable = {t for t in tokens if doc_freq.get(t, 0) > 0}
    need = 1 if len(answerable) < 4 else math.ceil(len(answerable) * 0.5)
    exact = query.strip().lower()

    def admitted(e: Entry) -> bool:
        have = set(e.tokens)
        return e.name.lower() == exact or (gate in have and sum(1 for t in answerable if t in have) >= need)

    scored = [(math.inf if e.name.lower() == exact else _bm25(tokens, e.tokens, avg_dl, doc_freq, n), e)
              for e in entries if admitted(e)]
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [e for _, e in scored[:limit]]


def _record(entry: Entry) -> dict[str, Any]:
    required = (entry.definition.get("function") or {}).get("parameters", {}).get("required")
    desc = entry.description if len(entry.description) <= 500 else entry.description[:500] + "…"
    return {"source": "mcp" if entry.source_name.startswith("mcp-") else "plugin", "source_name": entry.source_name,
            "description": desc,
            "required": [r[:64] for r in (required if isinstance(required, list) else []) if isinstance(r, str)][:32]}


# Hosted connector search (the Nous gateway) is not part of this build. A session that offers
# manage_connections gets the answer the old code gave a user who never set connectors up.
_CONNECTORS_NOT_SET_UP = {"status": "not_set_up", "hint": (
    "Hosted connectors are not set up for this user yet. Call manage_connections to connect the app first; that "
    "sets them up. Hosted apps (Gmail, Calendar, Notion and more) are then searchable. If the request is better "
    "served by the tools above, use those instead.")}


def tool_search(args: Mapping[str, Any], surface: Any) -> str:
    queries, err = _string_list(args, "queries", dedupe=False, max_items=MAX_QUERIES,
                                retry="Retry with fewer, more targeted queries.")
    if err or queries is None:
        return err or _error("queries must be a non-empty list of strings")
    config = surface.search
    raw = args.get("limit")
    limit = config.search_default_limit if raw is None else _clamped(raw, config.search_default_limit, 1,
                                                                     config.max_search_limit)
    entries = catalog(surface)
    counts = Counter(_label(e.source_name) for e in entries)
    sources = [{"name": name, "tool_count": counts[name]} for name in sorted(counts)]
    results, tools = [], {}
    for query in queries:
        hits = search(entries, query, limit)
        for hit in hits:
            tools.setdefault(hit.name, _record(hit))
        group: dict[str, Any] = {"query": query, "matches": [h.name for h in hits]}
        if not hits and sources:
            group["available_sources"] = sources
            group["hint"] = ("This query returned no lexical matches, but the sources above are connected and their "
                             "tools remain available. Retry tool_search with the service name plus a concrete action "
                             "or object before concluding the capability is unavailable.")
        results.append(group)
    payload: dict[str, Any] = {"queries": queries, "total_available": len(entries), "results": results, "tools": tools}
    if "manage_connections" in _session_names(surface):
        payload["connectors"] = _CONNECTORS_NOT_SET_UP
    return json.dumps(payload, ensure_ascii=False)


def _unavailable(name: str) -> str:
    return (f"'{name}' is not available in this execution context. "
            "Don't retry it — state the assumption and proceed with the work.")


def _out_of_scope(name: str, surface: Any) -> str | None:
    """A GUI-surface tool outside a desktop session: tool_search can never satisfy it, so say why."""
    if surface.toolset_of(name) in registry.CLIENT_SURFACE_TOOLSETS | registry.SESSION_PLATFORM_TOOLSETS.keys():
        return (f"'{name}' needs a desktop-app session with a GUI surface (preview/terminal panes). "
                "This session has none: use it only from the Hermes desktop app, not via tool_search.")
    return None


def _session_names(surface: Any) -> frozenset[str]:
    return frozenset(fn_name(d) for d in surface.reachable)


def _session_unavailable(name: str, surface: Any) -> str | None:
    """A core tool this session lacks, deferred or not: tool_search cannot surface it here."""
    if name in _session_names(surface) or name not in registry.CORE_TOOLS or name not in surface.registered:
        return None
    return _out_of_scope(name, surface) or _unavailable(name)


def _not_deferrable(name: str, surface: Any) -> str:
    """Two mistakes need opposite corrections: a directly-listed tool (call it directly) and an unknown
    name (typically a deferred tool cited by its bare suffix)."""
    if name in registry.CORE_TOOLS or name in surface.registered:
        if name not in _session_names(surface):
            return _unavailable(name)
        return f"'{name}' is a directly-listed tool, not a deferred one. Call it directly instead of via tool_call."
    candidates = sorted(n for n in surface.registered if n.endswith(f"__{name}"))
    hint = (f" Did you mean {', '.join(repr(c) for c in candidates)}?" if candidates
            else " Use tool_search to find the exact name.")
    return (f"'{name}' is not a known tool name. Deferred tools must be invoked through tool_call by the exact "
            f"name tool_search returns (e.g. mcp__<server>__{{tool}}).{hint}")


def tool_describe(args: Mapping[str, Any], surface: Any) -> str:
    names, err = _string_list(args, "names", dedupe=True, max_items=MAX_DESCRIBE,
                              retry="Retry with fewer names per call.")
    if err or names is None:
        return err or _error("names must be a non-empty list of strings")
    by_name = {e.name: e.definition["function"] for e in catalog(surface)}
    tools: dict[str, Any] = {}
    not_found: list[str] = []
    errors: dict[str, str] = {}
    for name in names:
        if (fn := by_name.get(name)) is not None:
            tools[name] = {"description": fn.get("description", ""), "parameters": fn.get("parameters", {})}
        elif unavailable := _session_unavailable(name, surface):
            errors[name] = unavailable
        elif name in surface.registered and not is_deferrable(name, surface.toolset_of(name), surface.search.defer):
            errors[name] = _not_deferrable(name, surface)
        else:
            not_found.append(name)
    result: dict[str, Any] = {"tools": tools}
    if not_found:
        result["not_found"] = not_found
        result["hint"] = "Names in not_found are not currently available. Re-run tool_search to refresh."
    if errors:
        result["errors"] = errors
    return json.dumps(result, ensure_ascii=False)


def _entries(args: Mapping[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    """`{"calls": [{name, arguments}]}`, tolerating the legacy single shape and JSON-string envelopes."""
    raw = args.get("calls")
    if raw is None:
        if not str(args.get("name") or "").strip():
            return [], "tool_call requires 'calls' (an array of {name, arguments})"
        raw = [{"name": args.get("name"), "arguments": args.get("arguments")}]
    if isinstance(raw, str):
        try:
            raw = json.loads(raw, strict=False)  # models leave literal newlines inside long strings
        except json.JSONDecodeError as e:
            return [], f"tool_call 'calls' is not valid JSON: {e}"
    raw = [raw] if isinstance(raw, dict) else raw
    if not isinstance(raw, list) or not raw:
        return [], "tool_call 'calls' must be a non-empty array of {name, arguments}"
    entries = []
    for i, item in enumerate(raw):
        entry, problem = _entry_of(i, item)
        if problem:
            return [], problem
        entries.append(entry)
    return entries, None


def _entry_of(i: int, item: Any) -> tuple[dict[str, Any], str | None]:
    if not isinstance(item, dict):
        return {}, f"tool_call calls[{i}] must be an object with 'name' and 'arguments'"
    name = str(item.get("name") or "").strip()
    if not name:
        return {}, f"tool_call calls[{i}] requires a 'name'"
    if name in NAMES:
        return {}, f"tool_call cannot invoke '{name}' (it is itself a bridge tool)"
    arguments = item.get("arguments")
    if arguments is None or (isinstance(arguments, str) and not arguments.strip()):
        arguments = {}  # how some gateways spell "no arguments" for a parameterless tool
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments, strict=False)
        except json.JSONDecodeError as e:
            return {}, f"tool_call calls[{i}].arguments is not valid JSON: {e}"
    if not isinstance(arguments, dict):
        return {}, f"tool_call calls[{i}].arguments must be an object"
    return {"name": name, "arguments": arguments}, None


def _batch_error(entries: list[dict[str, Any]]) -> str:
    """Restate the valid shape with the caller's own first entry: small models re-send an identical batch
    when told only the constraint."""
    first = entries[0]
    args = json.dumps(first.get("arguments", {}), ensure_ascii=False, separators=(",", ":"))
    args = "{...}" if len(args) > 1500 else args
    retry = '{{"calls":[{{"name":{},"arguments":{}}}]}}'.format(json.dumps(first["name"], ensure_ascii=False), args)
    rest = (f" then issue the remaining {len(entries) - 1} call(s) as separate tool_call invocations"
            if len(entries) > 1 else "")
    return (f"tool_call takes exactly one entry for local tools; you sent {len(entries)}. Retry with only: {retry}"
            f"{rest}. Only connectors__ names may be batched together.")


def resolve_call(args: Mapping[str, Any], surface: Any) -> tuple[str, dict[str, Any]] | str:
    """The tool a tool_call names and its arguments, or the error text to answer instead."""
    entries, err = _entries(args)
    if err:
        return _error(err)
    if len(entries) > 1:
        return _error(_batch_error(entries))
    name, arguments = entries[0]["name"], entries[0]["arguments"]
    reachable = {e.name for e in catalog(surface)}
    if name not in reachable:
        if unavailable := _session_unavailable(name, surface):
            return _error(unavailable)
        if not is_deferrable(name, surface.toolset_of(name), surface.search.defer):
            return _error(_not_deferrable(name, surface))
        return _error(_out_of_scope(name, surface) or (
            _unavailable(name) if name in registry.CORE_TOOLS and name in surface.registered
            else f"'{name}' is not available in this session. Use tool_search to find tools you can call."))
    return name, arguments


_LITERAL_KEYS = frozenset({"const", "default", "enum", "example", "examples"})


def _nullable_schema(node: Any) -> Any:
    """A JSON Schema copy honouring OpenAPI `nullable: true`, which coercion already accepts."""
    if isinstance(node, list):
        return [_nullable_schema(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {k: (v if k in _LITERAL_KEYS else _nullable_schema(v)) for k, v in node.items() if k != "nullable"}
    if node.get("nullable") is not True:
        return out
    kind = out.get("type")
    kind = [kind] if isinstance(kind, str) else kind
    if isinstance(kind, list):
        out["type"] = kind if "null" in kind else [*kind, "null"]
        return out
    return {"anyOf": [out, {"type": "null"}]}


def _path(error: Any) -> str:
    path = "arguments"
    for part in getattr(error, "absolute_path", ()):
        if isinstance(part, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", part):
            path += f".{part}"
        else:
            path += f"[{part if isinstance(part, int) else json.dumps(part, ensure_ascii=False)}]"
    return path


def _handler_applies_limit(error: Any, own: Any) -> bool:
    """A number over its maximum or a list over its length limit, when the tool's own schema states that
    limit: a direct call reaches the handler, which cuts or refuses it, so the bridge must not differ."""
    upper = error.validator in ("maximum", "exclusiveMaximum") or (
        error.validator == "maxItems" and error.schema.get("minItems") != error.schema.get("maxItems"))
    node = own
    for part in error.absolute_schema_path:
        in_object = isinstance(node, dict) and part in node
        in_list = isinstance(node, list) and isinstance(part, int) and 0 <= part < len(node)
        if not (in_object or in_list):
            return False
        node = node[part]
    return upper and node == error.validator_value


def validate(name: str, args: dict[str, Any], served: Mapping[str, Any], own: Any) -> str | None:
    """A deferred tool is called blind (schema unseen), so its arguments are checked here against the
    schema tool_describe served: the required probe first, then JSON Schema on the coerced copy."""
    params = served.get("parameters")
    if not isinstance(params, dict):
        return None
    hint = "Retry tool_call with 'arguments' matching the parameters schema above."
    required = params.get("required")
    missing = [r for r in required if isinstance(r, str) and r not in args] if isinstance(required, list) else []
    if missing:
        return _error(f"tool_call to '{name}' is missing required argument(s): {', '.join(missing)}. "
                      "The tool was NOT invoked.", path="arguments", constraint="required", parameters=params,
                      hint=hint)
    from jsonschema.exceptions import best_match
    from jsonschema.validators import validator_for

    from hermes_agent.tools.coerce import coerce_value

    schema = _nullable_schema(params)
    validator = validator_for(schema)
    validator.check_schema(schema)
    errors = (e for e in validator(schema).iter_errors(coerce_value(dict(args), own or params))
              if not _handler_applies_limit(e, own))
    error = best_match(errors)
    if error is None:
        return None
    path, constraint = _path(error), str(error.validator or "schema")
    detail = re.sub(r"\s+", " ", str(error.message)).strip()
    detail = detail[:597] + "..." if len(detail) > 600 else detail
    return _error(f"tool_call to '{name}' failed argument validation at {path} ({constraint}): {detail}. "
                  "The tool was NOT invoked.", path=path, constraint=constraint, parameters=params, hint=hint)

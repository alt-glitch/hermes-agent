"""The `session_search` tool: recall over the conversations in `state.db`, no model calls.

The arguments pick one of five shapes: discovery (`query`: matching sessions, one per lineage, the
top one hydrated), scroll (`session_id` + `around_message_id`), search inside a session's
compression lineage (`query` + `session_id`), read (`session_id` alone, also as a
`<profile>/<id>` link) and browse (no arguments). Rows still in the caller's live context are
never returned as recall: the model already has them.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from hermes.core.clock import host_zone
from hermes.core.home import RESERVED_NAMES, Home, ProfileId, ProfileState
from hermes.tools.registry.dispatch import tool_error
from hermes.tools.knowledge.session_search import discovery
from hermes.tools.knowledge.session_search.state_db import Reader, Sort, Unavailable
from hermes.tools.knowledge.session_search.recall import Recall, clamp, time_bound
from hermes.tools.knowledge.session_search.shaping import Shaper
from hermes.tools.registry.types import ToolContext

_UNAVAILABLE = ("Hermes can't open its session history right now: the session database could not be opened. "
                "Sessions will not be saved until this is fixed. Run `hermes doctor --fix` to diagnose and repair.")
_EXCLUDE_CAP = 20


def session_search(args: Mapping[str, Any], ctx: ToolContext) -> str:
    args = {key: _bindable(value) for key, value in args.items()}
    session_id, profile = args.get("session_id"), args.get("profile")
    if isinstance(session_id, str) and "/" in session_id:  # an `@session:<profile>/<id>` link; ids hold no "/"
        named, _, ident = session_id.partition("/")
        if ident:
            session_id = ident
            if named and (profile is None or not str(profile).strip()):
                profile = named
    home, current, other = ctx.home, ctx.session_id or None, None
    try:
        if profile and (other := _profile_home(ctx.home, profile)) is not None:
            home, current = other, None
        db = Reader.open(home.path / "state.db")
    except (ValueError, Unavailable) as error:
        if other is None and isinstance(error, Unavailable):
            return tool_error(_UNAVAILABLE, success=False)
        return tool_error(f"profile '{profile}': {error}", success=False)
    try:
        link = (str(profile).strip() if profile else "") or ctx.home.profile.name
        recall = Recall(db, Shaper(host_zone(ctx.environ)), current, link)
        return _dispatch(recall, args, session_id, profile)
    finally:
        db.close()


def _bindable(value: Any) -> Any:
    """Text SQLite can bind: a lone surrogate (valid in JSON, not in UTF-8) becomes `?`."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    return [_bindable(v) for v in value] if isinstance(value, list) else value


def _profile_home(own: Home, raw: Any) -> Home | None:
    """Another profile's home, read-only; None when `raw` is blank."""
    if not str(raw).strip():
        return None
    profile = ProfileId.parse(raw)
    if not profile.is_default and profile.name in RESERVED_NAMES:
        raise ValueError(f"Profile name {profile.name!r} is reserved — it collides with either the Hermes installation "
                         "itself or a common system binary.  Pick a different name.")
    if own.store.state(profile) is not ProfileState.LIVE:
        raise ValueError(f"profile '{profile}' does not exist")
    return own.store.home(profile)


def _dispatch(recall: Recall, args: Mapping[str, Any], session_id: Any, profile: Any) -> str:
    """A scroll anchor wins; a query with a session searches inside it instead of reading it whole."""
    query = args.get("query") or ""
    sid = session_id.strip() if isinstance(session_id, str) else ""
    has_query = isinstance(query, str) and bool(query.strip())
    if sid and args.get("around_message_id") is not None:
        return recall.scroll(sid, args["around_message_id"], args.get("window", 5))
    if sid and not has_query:
        return recall.read_scoped(sid, profile)
    limit = clamp(args.get("limit"), 3 if has_query else 10, 1, 10)
    if not has_query:
        return recall.browse(limit)
    try:
        after, before = time_bound(args.get("after")), time_bound(args.get("before"))
    except ValueError as error:
        return tool_error(str(error), success=False)
    sort_raw, roles_raw, detail = args.get("sort"), args.get("role_filter"), args.get("detail", "adaptive")
    sort_text = sort_raw.strip().lower() if isinstance(sort_raw, str) else None
    sort: Sort = "newest" if sort_text == "newest" else "oldest" if sort_text == "oldest" else None
    roles = tuple(r.strip() for r in roles_raw.split(",") if r.strip()) if isinstance(roles_raw, str) else ()
    full = isinstance(detail, str) and detail.strip().lower() == "full"
    search = discovery.Search(query.strip(), roles or ("user", "assistant"), limit, sort, full, after, before)
    if sid:
        return discovery.in_session(recall, sid, search, profile)
    return discovery.discover(recall, search, _excluded(args.get("exclude_session_ids")))


def _excluded(raw: Any) -> list[str]:
    """Ids already inspected this task, deduped and capped so a runaway list cannot fan out lineage walks."""
    items = [raw] if isinstance(raw, str) else list(raw) if isinstance(raw, (list, tuple)) else []
    out: list[str] = []
    for item in items:
        sid = item.strip() if isinstance(item, str) else ""
        if sid and sid not in out:
            out.append(sid)
        if len(out) >= _EXCLUDE_CAP:
            break
    return out

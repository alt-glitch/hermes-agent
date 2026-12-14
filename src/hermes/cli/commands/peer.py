"""`hermes peer`: other Hermes gateways registered as peers, and their agents messaged over the peer's API server
(`main`'s `hermes_cli/subcommands/peer.py`).

A peer is a gateway serving the `api_server` platform; its stock API is the transport. `dm` finds (or creates)
the remote agent's canonical "Bot Chat" session and runs one turn in it, the cross-machine twin of
`hermes -p <bot> chat -c "Bot Chat"`; `run`, `status` and `stop` do the same turn through the asynchronous
Runs API. Peers live in config.yaml under `bot_peers` (`{name: {url, note}}`); a peer's key is the secret
`HERMES_PEER_<NAME>_KEY` in the profile's `.env`. `<peer>/<profile>` addresses the peer's `/p/<profile>/`
mirror.
"""

import http.client
import json
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import IO, TYPE_CHECKING

from hermes.agent.silence import delivered
from hermes.cli.commands.config import effective
from hermes.core.config.store import ConfigStore
from hermes.core.profiles.names import canonical
from hermes.core.text import sanitize_display_text

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.peer import Add, Dm, Remove, Run, RunRef
    from hermes.core.config.env import EnvFile
    from hermes.core.config.yaml import Document

BOT_CHAT_TITLE = "Bot Chat"
DEFAULT_PROFILE_HANDLE = "hermes"
"""The @handle Bot Mode shows for a host's default profile."""
# A peer's answer for a `/p/<profile>/` prefix naming no profile it serves (its prefix middleware's verdict).
_UNKNOWN_PROFILE_CODE = "profile_unknown"
_UNKNOWN_PROFILE_ERROR = "Unknown or unconfigured profile"
DM_TIMEOUT_S = 600   # one synchronous agent turn can take minutes
LIST_TIMEOUT_S = 30
_PEER_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_PROFILE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
_TURN_AUTHOR = "HERMES_TURN_AUTHOR"

type Json = dict[str, object]


class PeerError(Exception):
    """The peer answered something that is not a usable API answer; the message is the person's."""


@dataclass(frozen=True, slots=True)
class Peer:
    name: str
    url: str
    note: str = ""


def key_variable(name: str) -> str:
    return f"HERMES_PEER_{name.upper().replace('-', '_')}_KEY"


def _peers(ctx: Context[object]) -> dict[str, object]:
    found = effective.config(ctx, "hermes peer").get("bot_peers")
    return dict(found) if isinstance(found, dict) else {}


def _peer(name: str, entry: object) -> Peer | None:
    if not isinstance(entry, dict) or not entry.get("url"):
        return None
    return Peer(name, str(entry["url"]), str(entry.get("note") or ""))


def _secret(ctx: Context[object], name: str) -> str:
    return (effective.secrets(ctx).get(key_variable(name)) or "").strip()


class _SameOriginAuth(urllib.request.HTTPRedirectHandler):
    """Follows a redirect, but never carries the bearer key to another origin: a peer URL is the person's,
    and a compromised or intercepted peer could otherwise collect the key (`main`'s `open_credentialed_url`)."""

    def redirect_request(self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str,
                         headers: http.client.HTTPMessage, newurl: str) -> urllib.request.Request | None:
        follow = super().redirect_request(req, fp, code, msg, headers, newurl)
        if follow is not None and _origin(newurl) != _origin(req.full_url):
            for header in [h for h in follow.headers if h.lower() == "authorization"]:
                del follow.headers[header]
            follow.unredirected_hdrs.pop("Authorization", None)
        return follow


def _origin(url: str) -> tuple[str, str]:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme.lower(), parts.netloc.lower()


def _request(url: str, key: str, *, method: str = "GET", body: Json | None = None, timeout: float = LIST_TIMEOUT_S,
             headers: Mapping[str, str] | None = None) -> Json:
    """One API call; its JSON object. Raises `urllib.error.HTTPError` for an error answer, `OSError` (also
    `urllib.error.URLError`, `TimeoutError`) when the peer cannot be reached, `PeerError` for an answer that is
    not a JSON object."""
    request = urllib.request.Request(
        url, data=json.dumps(body).encode() if body is not None else None, method=method,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "hermes-peer-dm",
                 **(headers or {})})
    try:
        with urllib.request.build_opener(_SameOriginAuth()).open(request, timeout=timeout) as response:
            payload = response.read().decode("utf-8", "replace")
    except http.client.HTTPException as error:
        if isinstance(error, OSError):   # RemoteDisconnected: the peer could not be reached
            raise
        raise PeerError(f"Peer sent a malformed HTTP response: {sanitize_display_text(str(error)[:200])}") from error
    try:
        parsed = json.loads(payload)
    except ValueError:
        raise PeerError(f"Peer returned non-JSON response: {sanitize_display_text(payload[:200])}") from None
    if not isinstance(parsed, dict):
        raise PeerError("Peer returned a non-object JSON response")
    return parsed


def _detail(error: urllib.error.HTTPError) -> str:
    """The peer's own error message, else the start of its answer."""
    try:
        body = error.read().decode("utf-8", "replace")
    except OSError:
        return sanitize_display_text(str(error))
    try:
        parsed = json.loads(body)
    except ValueError:
        return sanitize_display_text(body[:200])
    inner = parsed.get("error") if isinstance(parsed, dict) else None
    message = inner.get("message") if isinstance(inner, dict) else None
    return sanitize_display_text(str(message or body[:200]))


def _lacks_profile(error: Exception) -> bool:
    """The peer's own "no such profile" verdict: the 404 its `/p/<profile>/` prefix answers before any handler
    runs. Its `code` decides; an older peer's body without one is read by its fixed sentence."""
    if not isinstance(error, urllib.error.HTTPError) or error.code != 404:
        return False
    try:
        body = json.loads(error.read().decode("utf-8", "replace"))
    except (OSError, ValueError):
        return False
    if not isinstance(body, dict):
        return False
    if "code" in body:
        return body["code"] == _UNKNOWN_PROFILE_CODE
    return body.get("error") == _UNKNOWN_PROFILE_ERROR


def _base(peer: Peer, profile: str | None, key: str) -> str:
    """The mirror a target addresses. Bot Mode shows a peer's default profile as @hermes; an up-to-date peer
    aliases `/p/hermes` to its default itself. An older peer answers the same 404 for "no such profile" and for
    a `hermes` profile it does not serve, so that answer becomes an error naming `<peer>/default` rather than a
    guess that could deliver into the wrong agent (main #118076)."""
    url = peer.url.rstrip("/")
    base = f"{url}/p/{urllib.parse.quote(profile, safe='')}" if profile else url
    if profile != DEFAULT_PROFILE_HANDLE:
        return base
    try:
        _request(f"{base}/health", key)
    except (OSError, PeerError) as error:
        if _lacks_profile(error):
            raise LookupError(
                f"Peer '{peer.name}' answered that it serves no '{DEFAULT_PROFILE_HANDLE}' profile. That answer is "
                f"ambiguous: an up-to-date gateway gives it when it does not serve its default profile, and an older "
                f"one also when it has a '{DEFAULT_PROFILE_HANDLE}' profile it does not serve. If the peer serves its "
                f"default profile, address that bot as {peer.name}/default.") from error
    return base


def _find_bot_chat(base: str, key: str) -> str | None:
    """The remote Bot Chat's session id. Bot Mode hides canonical chats, so the lookup asks for hidden ones by
    exact title (an older peer ignores the parameters and answers its visible listing, main #91583)."""
    query = urllib.parse.urlencode({"limit": 200, "title": BOT_CHAT_TITLE, "include_hidden": 1})
    listing = _request(f"{base}/api/sessions?{query}", key).get("data")
    for session in listing if isinstance(listing, list) else ():
        if isinstance(session, dict) and str(session.get("title") or "").strip() == BOT_CHAT_TITLE:
            return str(session.get("id") or "") or None
    return None


def _ensure_bot_chat(base: str, key: str) -> str:
    if existing := _find_bot_chat(base, key):
        return existing
    try:
        created = _request(f"{base}/api/sessions", key, method="POST",
                           body={"title": BOT_CHAT_TITLE, "source": "bot_peer_dm"})
    except urllib.error.HTTPError as error:
        detail = _detail(error)
        if error.code == 400 and "title" in detail.lower():
            raise PeerError(
                f"Peer already has a '{BOT_CHAT_TITLE}' session but it is hidden and the peer's gateway is too old "
                f"to expose hidden sessions to this lookup (HTTP 400: {detail}). Update the peer's hermes-agent, or "
                f"unhide the session there: PATCH /api/sessions/<id> {{\"hidden\": false}}.") from error
        raise
    row = created.get("session")
    session = row if isinstance(row, dict) else created   # the API wraps the row: {"object", "session": {...}}
    session_id = str(session.get("id") or session.get("session_id") or "")
    if not session_id:
        raise PeerError("Peer did not return a session id for the new Bot Chat")
    return session_id


def _target(raw: str) -> tuple[str, str | None]:
    """`<peer>` or `<peer>/<profile>`; the profile as the peer stores it (lowercase, `default` in any case)."""
    peer, _, profile = (raw or "").strip().partition("/")
    peer, profile = peer.strip(), profile.strip()
    if not peer:
        raise ValueError("Peer name required (hermes peer dm <peer>[/<agent>] ...)")
    if profile and not _PROFILE.match(profile):
        raise ValueError(f"Invalid agent/profile name: {profile!r}")
    return peer, canonical(profile) if profile else None


def _clean(value: object) -> str | None:
    """Text without control, surrogate or unassigned characters, at most 200 characters; None when empty."""
    if not isinstance(value, str):
        return None
    text = "".join(ch for ch in value if unicodedata.category(ch) not in ("Cc", "Cs", "Cn", "Co")).strip()
    return text[:200] or None


def _author(environ: Mapping[str, str]) -> Json | None:
    """The sender a Bot Mode dispatcher put in `HERMES_TURN_AUTHOR` (`{id, name, is_bot[, hops]}`, main's
    `parse_turn_author`), sent with the turn so the peer's agent knows who wrote it; None for a person."""
    try:
        raw = json.loads(environ.get(_TURN_AUTHOR) or "null")
    except ValueError:
        return None
    if not isinstance(raw, dict):
        return None
    flag = raw.get("is_bot")
    is_bot = flag.strip().lower() in ("true", "1", "yes") if isinstance(flag, str) else (
        isinstance(flag, (bool, int)) and bool(flag))
    author: Json = {"id": _clean(raw.get("id")), "name": _clean(raw.get("name")), "is_bot": is_bot}
    if author["id"] is None and author["name"] is None:
        return None
    hops = raw.get("hops")
    if isinstance(hops, int) and not isinstance(hops, bool) and 0 < hops <= 1000:
        author["hops"] = hops
    origin, ident = _clean(raw.get("origin")), author["id"]
    if origin and isinstance(ident, str) and ident.startswith("bot:") and "/" not in ident:
        author["id"] = _clean(f"bot:{origin}/{ident.removeprefix('bot:')}")
    return author


def _turn(ctx: Context[object], message: str, key: str, **extra: object) -> Json:
    body: Json = {key: message, **extra}
    if (author := _author(ctx.environ)) is not None:
        body["author"] = author
    return body


def _failure(name: str, error: Exception) -> int:
    if isinstance(error, urllib.error.HTTPError):
        print(f"Peer '{name}' rejected the request (HTTP {error.code}): {_detail(error)}", file=sys.stderr)
    else:
        print(f"Could not reach peer '{name}': {sanitize_display_text(str(error))}", file=sys.stderr)
    return 1


def _emit(as_json: bool, payload: Json, lines: list[str]) -> int:
    if as_json:
        print(json.dumps(payload))
    else:
        for line in lines:
            print(sanitize_display_text(line))
    return 0


def _message(given: str | None) -> str:
    message = (given or "").strip()
    if not message and not sys.stdin.isatty():
        message = sys.stdin.read().strip()
    return message


# Registry -----------------------------------------------------------------------------------------------------


def add(ctx: Context[Add]) -> int:
    args = ctx.args
    name = (args.name or "").strip().lower()
    if not _PEER_NAME.match(name):
        print(f"Invalid peer name: {name!r} (lowercase, digits, -, _; max 64)", file=sys.stderr)
        return 2
    url = (args.url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        print("Peer --url must be an http(s) gateway base URL, e.g. http://spark.lan:8377", file=sys.stderr)
        return 2
    entry: Json = {"url": url.rstrip("/"), **({"note": args.note.strip()} if args.note else {})}

    def register(doc: Document) -> None:
        found = doc.get(("bot_peers",))
        doc.set(("bot_peers",), {**(found if isinstance(found, dict) else {}), name: entry})

    store = ConfigStore(ctx.home.path)
    store.update(register)
    variable = key_variable(name)
    if key := (args.key or "").strip():
        def remember(env: EnvFile) -> None:
            env.set(variable, key)

        store.update_env(remember)
        print(f"Peer '{name}' saved ({url}) — key stored as {variable} in ~/.hermes/.env")
    else:
        print(f"Peer '{name}' saved ({url}). No key given — set the peer's API_SERVER_KEY with:\n"
              f"  hermes peer add {name} --url {url} --key <key>\n"
              f"  (or add {variable}=<key> to ~/.hermes/.env)")
    return 0


def remove(ctx: Context[Remove]) -> int:
    name = (ctx.args.name or "").strip().lower()
    if name not in _peers(ctx):
        print(f"No peer named '{name}'.", file=sys.stderr)
        return 1

    def forget(doc: Document) -> None:
        found = doc.get(("bot_peers",))
        doc.set(("bot_peers",), {k: v for k, v in (found if isinstance(found, dict) else {}).items() if k != name})

    ConfigStore(ctx.home.path).update(forget)
    print(f"Peer '{name}' removed (its {key_variable(name)} entry in .env is kept; delete it manually if unused).")
    return 0


def listing(ctx: Context[object]) -> int:
    """`hermes peer list` (`ls`), also bare `hermes peer`."""
    peers = _peers(ctx)
    if not peers:
        print("No peers registered. Add one: hermes peer add <name> --url http://host:port --key <API_SERVER_KEY>")
        return 0
    for name in sorted(peers):
        found = peers[name]
        entry: Mapping[str, object] = found if isinstance(found, dict) else {}
        has_key = "key set" if _secret(ctx, name) else f"NO KEY ({key_variable(name)} unset)"
        note = f" — {entry.get('note')}" if entry.get("note") else ""
        print(f"{name}\t{entry.get('url', '?')}\t[{has_key}]{note}")
    return 0


# Remote verbs -------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Remote:
    peer: Peer
    profile: str | None
    key: str
    base: str


def _remote(ctx: Context[object], target: str) -> _Remote | int:
    """The addressed peer, its key and the base URL its mirror answers on; else the exit code after the
    message (2 for a malformed target, 1 for an unknown peer, a missing key or an ambiguous profile)."""
    try:
        name, profile = _target(target)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    peer = _peer(name, _peers(ctx).get(name))
    if peer is None:
        print(f"No peer named '{name}'. Run: hermes peer list", file=sys.stderr)
        return 1
    if not (key := _secret(ctx, name)):
        print(f"No API key for peer '{name}'. Set it: hermes peer add {name} --url <url> --key <key> "
              f"(or add {key_variable(name)}=<key> to ~/.hermes/.env)", file=sys.stderr)
        return 1
    try:
        return _Remote(peer, profile, key, _base(peer, profile, key))
    except LookupError as error:
        print(str(error), file=sys.stderr)
        return 1


def _durable(base: str, key: str) -> bool | None:
    """Whether the peer replays a run after a restart; None when it does not say."""
    try:
        features = _request(f"{base}/v1/capabilities", key).get("features")
    except (OSError, PeerError):
        return None
    contract = features.get("runs_idempotency") if isinstance(features, dict) else None
    if not isinstance(contract, dict) or not contract.get("supported"):
        return None
    return bool(contract.get("durable"))


def dm(ctx: Context[Dm]) -> int:
    remote = _remote(ctx, ctx.args.target)
    if isinstance(remote, int):
        return remote
    if not (message := _message(ctx.args.message)):
        print("Message required (argument or stdin).", file=sys.stderr)
        return 2
    name, session_id = remote.peer.name, ""
    try:
        session_id = _ensure_bot_chat(remote.base, remote.key)
        result = _request(f"{remote.base}/api/sessions/{urllib.parse.quote(session_id, safe='')}/chat", remote.key,
                          method="POST", body=_turn(ctx, message, "message"), timeout=DM_TIMEOUT_S)
    except PeerError as error:
        print(f"Peer '{name}': {sanitize_display_text(str(error))}", file=sys.stderr)
        return 1
    except OSError as error:
        # Timed out waiting for the answer once the Bot Chat is known: the peer took the turn and runs it to
        # the end whatever this client does, so "could not reach" would make the sender resend it. A timeout
        # wrapped in URLError happened while connecting or sending: then the message never arrived.
        if session_id and isinstance(error, TimeoutError):
            print(f"Peer '{name}' accepted the message but its turn is still running after {DM_TIMEOUT_S}s: the "
                  f"message is already in its Bot Chat (session {sanitize_display_text(session_id)}) and will be "
                  "answered there. The reply cannot come back on this call. Do NOT resend.", file=sys.stderr)
            return 1
        return _failure(name, error)
    if result.get("object") == "hermes.session.chat.queued":
        # The Bot Chat is open in the peer's desktop and its turn outlasted the wait: answered there.
        queued_in = result.get("session_id") or session_id
        return _emit(ctx.args.json, {"peer": name, "profile": remote.profile, "session_id": queued_in,
                                     "status": result.get("status") or "queued",
                                     "delivery_id": result.get("delivery_id")},
                     [f"Peer '{name}' has its Bot Chat open, so the message went into that chat (session "
                      f"{queued_in}) and is answered there. The reply cannot come back on this call. Do NOT resend."])
    answer = result.get("message")
    reply = delivered(str(answer.get("content") or "") if isinstance(answer, dict) else "")
    payload: Json = {"peer": name, "profile": remote.profile, "session_id": result.get("session_id") or session_id,
                     "reply": reply}
    return _emit(ctx.args.json, payload, [reply or "(no reply)"])


def run(ctx: Context[Run]) -> int:
    remote = _remote(ctx, ctx.args.target)
    if isinstance(remote, int):
        return remote
    if not (message := _message(ctx.args.message)):
        print("Message required (argument or stdin).", file=sys.stderr)
        return 2
    idempotency = (ctx.args.idempotency_key or f"peer-{uuid.uuid4().hex}").strip()
    if not idempotency or len(idempotency) > 255 or re.search(r"[\r\n\x00]", idempotency):
        print("Idempotency key must be 1-255 characters without control newlines.", file=sys.stderr)
        return 2
    name = remote.peer.name
    try:
        if _durable(remote.base, remote.key) is not True:
            print("Warning: this peer does not advertise restart-durable run replay; keep the run ID and avoid "
                  "blind retries after a gateway restart.", file=sys.stderr)
        session_id = _ensure_bot_chat(remote.base, remote.key)
        result = _request(f"{remote.base}/v1/runs", remote.key, method="POST",
                          body=_turn(ctx, message, "input", session_id=session_id),
                          headers={"Idempotency-Key": idempotency})
    except (OSError, PeerError) as error:
        return _failure(name, error)
    if not (run_id := str(result.get("run_id") or "")):
        print(f"Peer '{name}' did not return a run ID.", file=sys.stderr)
        return 1
    replayed = bool(result.get("replayed", False))
    payload: Json = {"peer": name, "profile": remote.profile, "session_id": session_id, "run_id": run_id,
                     "status": result.get("status") or "started", "idempotency_key": idempotency,
                     "replayed": replayed}
    return _emit(ctx.args.json, payload, [f"{run_id}: {payload['status']}{' (replayed)' if replayed else ''}",
                                          f"session_id: {session_id}", f"idempotency_key: {idempotency}"])


def _run_control(ctx: Context[RunRef], stop: bool) -> int:
    remote = _remote(ctx, ctx.args.target)
    if isinstance(remote, int):
        return remote
    if not (run_id := (ctx.args.run_id or "").strip()):
        print("Run ID required.", file=sys.stderr)
        return 2
    try:
        result = _request(f"{remote.base}/v1/runs/{urllib.parse.quote(run_id, safe='')}" + ("/stop" if stop else ""),
                          remote.key, method="POST" if stop else "GET", body={} if stop else None)
    except (OSError, PeerError) as error:
        return _failure(remote.peer.name, error)
    if ctx.args.json:
        print(json.dumps({"peer": remote.peer.name, "profile": remote.profile, **result}))
        return 0
    print(f"{run_id}: {sanitize_display_text(str(result.get('status', 'unknown')))}")
    if not stop and result.get("output"):
        print(sanitize_display_text(str(result["output"])))
    elif not stop and result.get("error"):
        print(sanitize_display_text(str(result["error"])), file=sys.stderr)
    return 0


def status(ctx: Context[RunRef]) -> int:
    return _run_control(ctx, stop=False)


def stop(ctx: Context[RunRef]) -> int:
    return _run_control(ctx, stop=True)

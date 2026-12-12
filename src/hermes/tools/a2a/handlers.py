"""A2A client tools. Peers, credentials and persistence are all scoped to the active profile."""

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed

from hermes.core.json import as_array, as_object, as_str
from hermes.core.scalars import parse_int
from hermes.tools.a2a import peer, signatures, wire
from hermes.tools.a2a.history import Logs
from hermes.tools.net import HttpError
from hermes.tools.registry.types import Status, ToolContext, ToolOutcome

type Args = Mapping[str, object]


def _arg(args: Args, key: str, *aliases: str) -> str:
    return next((text.strip() for k in (key, *aliases) if (text := as_str(args.get(k)))), "")


def _error(text: str) -> ToolOutcome:
    return ToolOutcome(text, Status.ERROR)


def _invalid_context() -> ToolOutcome:
    return _error("Error: context_id may only contain ASCII letters, digits, '-' and '_'.")


def a2a_discover(args: Args, ctx: ToolContext) -> str | ToolOutcome:
    url = _arg(args, "url")
    if not url:
        return _error("Error: 'url' is required (e.g. http://localhost:9999).")
    remote = peer.Peer(peer.public_url(url), url.rstrip("/"))
    try:
        card = peer.fetch(ctx, remote)
    except signatures.Rejected as error:
        return _error(f"Error: refusing the Agent Card at {remote.name} — {error}. "
                      "Its endpoints and skills are not shown.")
    except HttpError as error:
        return _error(f"Error: discovery failed — HTTP {error.status} from {remote.name}.")
    except peer.UNREACHABLE as error:
        ctx.cancel.check()
        return _error(f"Error: could not reach {remote.name} — {type(error).__name__}.")
    caps = as_object(card.get("capabilities")) or {}
    skills = [skill for skill in as_array(card.get("skills")) or [] if isinstance(skill, dict)]
    versions = ", ".join(f"{i.get('protocolBinding', '?')} v{i.get('protocolVersion', '?')}"
                         for i in peer.interfaces(card)) or f"v{card.get('protocolVersion', '?')} (pre-1.0 card)"
    lines = [f"Agent: {card.get('name', '?')}", f"Description: {card.get('description', '')}",
             f"URL: {peer.public_url(peer.endpoint(remote, card)[0])}", f"Protocol: {versions}",
             f"Streaming: {bool(caps.get('streaming'))}  Push: {bool(caps.get('pushNotifications'))}  "
             f"Auth required: {'yes' if card.get('security') else 'no'}", f"Skills ({len(skills)}):"]
    lines.extend(f"  - {s.get('name', s.get('id', '?'))}: {s.get('description', '')}" for s in skills[:20])
    return "\n".join(lines)


def a2a_call(args: Args, ctx: ToolContext) -> str | ToolOutcome:
    name, message = _arg(args, "agent", "agent_name", "name"), _arg(args, "message", "text", "task")
    context = _arg(args, "context_id", "contextId")
    if not name or not message:
        return _error("Error: both 'agent' and 'message' are required.")
    if context and not wire.file_safe(context):
        return _invalid_context()
    remote = (peer.Peer(peer.public_url(name), name.rstrip("/")) if name.startswith(("http://", "https://"))
              else peer.configured(ctx).get(name))
    if not remote or not remote.url:
        return _error(f"Error: unknown agent '{name}'. Configure it under 'a2a_agents' "
                      "in config.yaml or pass a full http(s):// URL.")
    reply = peer.send(ctx, remote, message, context)
    if reply.failed:
        return _error(reply.text)
    state = reply.state.removeprefix("TASK_STATE_").replace("_", "-").lower()
    header = f"[{remote.name} · context {reply.context}" + (f" · {state}" if state else "") + "]"
    body = reply.text or "(no text reply)"
    if reply.state == wire.INPUT_REQUIRED:
        body += f"\n\n(The peer needs more input — answer by calling a2a_call again with context_id '{reply.context}'.)"
    return f"{header}\n{body}"


def a2a_list(args: Args, ctx: ToolContext) -> str:
    peers = peer.configured(ctx)
    lines: list[str] = []
    if peers:
        lines.append(f"Configured peers ({len(peers)}):")
        for name, remote in peers.items():
            caps = f" caps: {', '.join(remote.capabilities)}" if remote.capabilities else ""
            lines.append(remote.mask(f"  - {name}: {peer.public_url(remote.url)} (auth: {remote.auth}){caps}"))
    else:
        lines.append("No peers configured. Add them under 'a2a_agents' in config.yaml.")
    if contexts := Logs(ctx.home.path).contexts():
        lines.append(f"\nPersisted conversations ({len(contexts)}) — recall with a2a_history:")
        lines.extend(f"  - {context}" for context in contexts[:25])
    lines.append("\n" + peer.metrics(ctx).summary())
    return "\n".join(lines)


def a2a_history(args: Args, ctx: ToolContext) -> str | ToolOutcome:
    context = _arg(args, "context_id", "contextId")
    if not context:
        return _error("Error: 'context_id' is required (see a2a_list for known conversations).")
    if not wire.file_safe(context):
        return _invalid_context()
    limit = max(1, min(parse_int(args.get("limit") or 50, 50), 200))
    rows = Logs(ctx.home.path).tail(context, limit)
    if not rows:
        return f"No persisted conversation for context '{context}'."
    lines = [f"Conversation {context} (last {len(rows)} messages):"]
    for role, text in rows:
        body = text.strip()
        lines.append(f"[{role}] {body[:1000] + ' …[truncated]' if len(body) > 1000 else body}")
    return "\n".join(lines)


def a2a_orchestrate(args: Args, ctx: ToolContext) -> str | ToolOutcome:
    capability, message = _arg(args, "capability"), _arg(args, "message", "task")
    context, mode = _arg(args, "context_id"), _arg(args, "mode").lower()
    if not message:
        return _error("Error: 'message' is required.")
    if not capability:
        return _error("Error: 'capability' is required (or use '*' for all peers).")
    if context and not wire.file_safe(context):
        return _invalid_context()
    matches = [remote for remote in peer.configured(ctx).values()
               if capability == "*" or capability in remote.capabilities]
    if not matches:
        return _error(f"Error: no configured peers advertise capability '{capability}'.")
    results: list[tuple[str, peer.Reply]] = []
    with ThreadPoolExecutor(max_workers=min(6, len(matches)), thread_name_prefix="a2a") as pool:
        pending = {pool.submit(peer.send, ctx, remote, message, context): remote.name for remote in matches}
        for done in as_completed(pending):
            reply = done.result()
            results.append((pending[done], reply))
            if mode == "first" and not reply.failed:
                for waiting in pending:
                    waiting.cancel()
                break
    results.sort(key=lambda row: row[0])
    if mode in ("first", "best"):
        successes = [(name, result.text or "(no reply)") for name, result in results if not result.failed]
        if not successes:
            return _error("\n".join(["All peers failed:", *(f"  {name}: {r.text}" for name, r in results)]))
        name, text = max(successes, key=lambda row: len(row[1]))
        return f"[{mode}: {name}]\n{text}"
    lines = [f"Orchestrated '{capability}' to {len(matches)} peer(s):"]
    for name, result in results:
        lines.extend((f"\n--- {name} ---", result.text or "(no reply)"))
    return "\n".join(lines)

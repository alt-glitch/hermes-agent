"""`manage_connections`: inspect plain MCP servers and install, enable, disable, remove or authorize
them with the user's consent, in the words the model has always read.

Every change asks first through `ToolContext.ask` (an `Approval` per server, a `Secret` per
credential it needs). Hosted accounts use their own authorization links, aliases and account list.
"""
import json
import re
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

<<<<<<< HEAD
from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.connectors import gateway, managed
=======
from hermes.core.config.store import ConfigStore
>>>>>>> rw-tools
from hermes.tools.mcp import commands
from hermes.tools.mcp.client.attempt import sdk
from hermes.tools.mcp.render import scrub
from hermes.tools.mcp.schema import tool_name
from hermes.tools.mcp.screening import problems
from hermes.tools.questions.types import Approval, ApprovalReply, Secret, SecretReply

if TYPE_CHECKING:
    from hermes.tools.mcp.hub import Hub
    from hermes.tools.registry.types import ToolContext

CONNECTOR_ACTIONS = ("display", "status", "connect", "reconnect", "rename")
MCP_ACTIONS = ("install", "enable", "disable", "remove", "authorize")
ALL_ACTIONS = CONNECTOR_ACTIONS + MCP_ACTIONS
STATUS_KINDS = ("all", "hosted", "mcp")
STATUS_STATES = ("connected", "needs_auth", "disabled", "error", "not_connected")
_ALIAS = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_INSTALL_FIELDS = frozenset({"url", "command", "args", "cwd", "headers", "env", "env_keys", "auth"})
_FIELDS = frozenset({"name", "mcp", "alias", "to"}) | _INSTALL_FIELDS
_VAR = re.compile(r"\$\{[A-Za-z_][A-Za-z0-9_]*\}")
_SECRET_HEADER = re.compile(
    r"^(?:(?:proxy-)?authorization|cookie|x-api-key|api-key|x-auth-token)$|token|secret|key|auth", re.IGNORECASE)
_SECRET_ENV = re.compile(r"TOKEN|SECRET|PASSW(?:OR)?D|API_?KEY|CREDENTIAL|PRIVATE_?KEY|AUTH(?:_TOKEN|_KEY)?",
                         re.IGNORECASE)
_LITERAL_PREFIXES = ("sk-", "ghp_", "gho_", "ghu_", "ghs_", "github_pat_", "xoxb-", "xoxp-", "AIza", "AKIA")
_SCHEME = re.compile(r"^(?:bearer|basic|token|digest)\s+", re.IGNORECASE)
_VERBS = {"install": "Install MCP server", "enable": "Enable MCP server", "disable": "Disable MCP server",
          "remove": "Remove MCP server", "authorize": "Authorize MCP server"}
_LAUNCH_KEYS = frozenset({"url", "command", "args", "cwd", "headers", "env", "auth"})
DEADLINE = 600.0
NO_CARD_NOTE = (
    "No connection card is drawn for this turn. Show any connect_url to the user so they open it in a browser, then "
    "ask them to say when they are done. Connected targets' tools are available now through tool_describe/tool_call "
    "and are named under tools_listing. A target with discovery_error is authorized but its tools are unavailable; "
    "retry discovery with manage_connections using that target's authorize or enable action without asking for "
    "consent again. Do not re-ask on your own for skipped or timed-out targets, but a later request from the USER for "
    "that same app is not a re-ask — run it.")
_STATUS_HINT = ("Use action 'install' with url or command to add a plain MCP server, 'enable'/'disable'/'remove' to "
                "manage configured ones, or 'authorize' for OAuth.")


def _error(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class McpTarget:
    name: str
    url: str | None = None
    command: str | None = None
    args: tuple[str, ...] = ()
    cwd: str | None = None
    headers: tuple[tuple[str, str], ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    env_keys: tuple[str, ...] = ()
    auth: str | None = None

    def installs(self) -> bool:
        return any((self.url, self.command, self.args, self.cwd, self.headers, self.env, self.env_keys, self.auth))

    def entry(self) -> dict[str, Any]:
        if self.url is not None:
            out: dict[str, Any] = {"url": self.url}
            if self.headers:
                out["headers"] = dict(self.headers)
            if self.auth == "oauth":
                out["auth"] = "oauth"
            return out
        out = {"command": self.command or ""}
        if self.args:
            out["args"] = list(self.args)
        if self.cwd:
            out["cwd"] = self.cwd
        env = dict(self.env)
        for key in self.env_keys:
            env.setdefault(key, f"${{{key}}}")
        if env:
            out["env"] = env
        return out


# --- reading the arguments --------------------------------------------------------------------------


def _strings(raw: Any, name: str) -> tuple[tuple[str, ...], str | None]:
    if raw is None:
        return (), None
    if not isinstance(raw, list) or any(not isinstance(item, str) for item in raw):
        return (), f"'{name}' must be a list of strings."
    return tuple(raw), None


def _pairs(raw: Any, name: str) -> tuple[tuple[tuple[str, str], ...], str | None]:
    if raw is None:
        return (), None
    if not isinstance(raw, dict):
        return (), f"'{name}' must be an object mapping strings to strings."
    if any(not isinstance(k, str) or not k.strip() or not isinstance(v, str) for k, v in raw.items()):
        return (), f"'{name}' must map non-empty string keys to string values."
    return tuple((k.strip(), v) for k, v in raw.items()), None


def _mcp_item(item: Mapping[str, Any], name: str) -> tuple[McpTarget | None, str | None]:
    if "alias" in item or "to" in item:
        return None, "'alias' and 'to' apply to hosted connectors only."
    text: dict[str, str | None] = {}
    for key in ("url", "command", "cwd", "auth"):
        value = item.get(key)
        if value is not None and not isinstance(value, str):
            return None, f"'{key}' must be a string."
        cleaned = value.strip() if isinstance(value, str) else ""
        text[key] = (cleaned.lower() if key == "auth" else cleaned) or None
    args, err = _strings(item.get("args"), "args")
    keys, err2 = _strings(item.get("env_keys"), "env_keys")
    headers, err3 = _pairs(item.get("headers"), "headers")
    env, err4 = _pairs(item.get("env"), "env")
    if problem := err or err2 or err3 or err4:
        return None, problem
    return McpTarget(name, text["url"], text["command"], args, text["cwd"], headers, env,
                     tuple(dict.fromkeys(k.strip() for k in keys if k.strip())), text["auth"]), None


def targets(raw: Any) -> tuple[list[tuple[str, str | None, str | None]], list[McpTarget], str | None]:
    """`connectors` as hosted `(slug, alias, to)` targets and MCP targets, or the error."""
    if raw is None:
        return [], [], None
    raw = [raw] if isinstance(raw, (str, dict)) else raw
    if not isinstance(raw, list):
        return [], [], "'connectors' must be a list of names or {name, mcp} objects."
    hosted: list[tuple[str, str | None, str | None]] = []
    mcp: list[McpTarget] = []
    for item in raw:
        if isinstance(item, dict):
            if unknown := sorted(set(item) - _FIELDS):
                return [], [], (f"unknown target field(s) {', '.join(unknown)}: a target is "
                                "{\"name\": \"<slug>\"} for a hosted connector or "
                                "{\"name\": \"<server>\", \"mcp\": true, ...} for a plain MCP server.")
            name = str(item.get("name") or "").strip()
            if not name:
                return [], [], "every target needs a non-empty 'name'."
            if item.get("mcp"):
                target, err = _mcp_item(item, name)
                if err or target is None:
                    return [], [], err
                if all(t.name.lower() != target.name.lower() for t in mcp):
                    mcp.append(target)
                continue
            if install := sorted(set(item) & _INSTALL_FIELDS):
                return [], [], f"MCP install field(s) {', '.join(install)} require \"mcp\": true on the target."
            entry = (name.lower(), _opt(item.get("alias")), _opt(item.get("to")))
        else:
            entry = (str(item or "").strip().lower(), None, None)
            if not entry[0]:
                return [], [], "every target needs a non-empty 'name'."
        if all((t[0], t[1]) != entry[:2] for t in hosted):
            hosted.append(entry)
    return hosted, mcp, None


def _opt(value: Any) -> str | None:
    return str(value).strip() if value is not None else None


def _literal_secret(value: str) -> bool:
    stripped = value.strip()
    return bool(stripped) and not _VAR.search(stripped) and _SCHEME.sub("", stripped).strip().startswith(
        _LITERAL_PREFIXES)


def _hygiene(target: McpTarget) -> str | None:
    for key in target.env_keys:
        if not _ENV_KEY.fullmatch(key):
            return f"Invalid env_keys entry {key!r}: expected an environment variable name like 'GITHUB_TOKEN'."
    for header, value in target.headers:
        only_ref = not value.strip() or bool(_VAR.fullmatch(_SCHEME.sub("", value.strip()).strip()))
        if (_SECRET_HEADER.search(header) or _literal_secret(value)) and not only_ref:
            suggested = re.sub(r"[^A-Z0-9]+", "_", f"{target.name}_{header}".upper()).strip("_")
            return (f"Refused raw credential in header {header!r}: never pass literal tokens in 'headers'. Put the "
                    f"variable name in 'env_keys' (e.g. [\"{suggested}\"]) and reference \"${{{suggested}}}\" in "
                    "'headers' so the user enters the secret via the masked card.")
    for key, value in target.env:
        if not _ENV_KEY.fullmatch(key):
            return f"Invalid env key {key!r}: expected an environment variable name."
        if (_SECRET_ENV.search(key) or _literal_secret(value)) and not _VAR.fullmatch(value.strip()):
            return (f"Refused raw secret in env[{key!r}]: secrets must not be stored in config.yaml or chat logs. Pass "
                    f"\"{key}\" in 'env_keys' instead so the user enters it via the masked card into .env.")
    return None


def _check_url(url: str) -> str | None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if (parsed.scheme == "https" and host) or (parsed.scheme == "http" and host in ("127.0.0.1", "localhost", "::1")):
        return None
    if parsed.scheme == "http":
        return (f"Refused non-loopback HTTP URL {url!r}: remote MCP servers must use https:// (plain http:// is "
                "allowed only for localhost / 127.0.0.1 / ::1).")
    return f"Invalid MCP server URL {url!r}: expected https://... (or http://localhost...)."


def _remote_wrapper(command: str, args: tuple[str, ...]) -> str | None:
    def wraps(token: str) -> bool:
        base = token.strip().rsplit("/", 1)[-1].lower()
        pkg = base.split("@", 1)[0] if not base.startswith("@") else base
        return pkg == "mcp-remote" or pkg.endswith("/mcp-remote") or base.startswith("mcp-remote@")

    if not (wraps(command) or any(wraps(a) for a in args)):
        return None
    hint = next((a for a in args if a.startswith(("http://", "https://"))), None)
    direct = f'Pass "url": "{hint}" directly instead.' if hint else 'Pass "url": "<server-url>" directly instead.'
    return ("Do not wrap remote MCP servers in 'mcp-remote': Hermes connects natively over Streamable HTTP and OAuth "
            f"2.1. {direct}")


def _check_install(t: McpTarget) -> str | None:
    if not _NAME.fullmatch(t.name):
        slug = re.sub(r"[^a-z0-9_-]+", "-", t.name.strip().lower()).strip("-_")[:64] or "my-mcp"
        return (f"Invalid MCP server name {t.name!r}: use 1-64 lowercase letters, digits, '-' or '_' "
                f"(e.g. {slug!r}).")
    if t.url and t.command:
        return f"MCP install target '{t.name}' must set either 'url' (remote) or 'command' (stdio), not both."
    if not t.url and not t.command:
        return (f"MCP install target '{t.name}' requires either 'url' (for a remote HTTP/OAuth MCP server) or "
                "'command' (for a local stdio MCP server).")
    if t.auth is not None and t.auth not in ("oauth", "none"):
        return f"Invalid 'auth' value {t.auth!r} for '{t.name}': expected 'oauth' or 'none'."
    if t.url is not None:
        if t.args or t.cwd:
            return f"Remote MCP server '{t.name}' takes 'url', not 'args' or 'cwd'."
        problem = _check_url(t.url)
    elif t.auth == "oauth":
        problem = f"Stdio MCP server '{t.name}' does not use 'auth': 'oauth'; pass 'env_keys' for credentials."
    elif t.headers:
        problem = f"Stdio MCP server '{t.name}' does not take HTTP 'headers'."
    else:
        problem = _remote_wrapper(t.command or "", t.args)
    if problem := problem or _hygiene(t):
        return problem
    issues = problems(t.name, t.entry())
    return f"MCP server '{t.name}' rejected: {'; '.join(issues)}" if issues else None


def _check_accounts(action: str, hosted: list[tuple[str, str | None, str | None]]) -> str | None:
    if action != "rename" and any(t[2] for t in hosted):
        return "'to' is the new name of an account and applies to action rename only."
    if action == "display" and any(t[1] for t in hosted):
        return "display takes connector slugs to suggest (e.g. [\"gmail\"]); accounts are named on connect."
    if action == "rename":
        if len(hosted) != 1 or not hosted[0][1] or not hosted[0][2]:
            return ("rename takes exactly one target {\"name\": \"<slug>\", \"alias\": \"<current name>\", \"to\": "
                    "\"<new name>\"}. Use action status to list each connector's accounts.")
        return _bad_alias("to", hosted[0][2])
    if any(t[1] for t in hosted) and len(hosted) > 1:
        return "a call with an 'alias' takes that one target only; name other accounts in separate calls."
    if action == "reconnect":
        return None
    return next((e for t in hosted if (e := _bad_alias("alias", t[1]))), None)


def _bad_alias(key: str, value: str | None) -> str | None:
    if value is None or _ALIAS.fullmatch(value):
        return None
    return (f"'{key}' {value!r} is not a valid account name: use 1-32 lowercase letters, digits or '-', starting with "
            "a letter or digit.")


def validate(action: str, hosted: list[tuple[str, str | None, str | None]], mcp: list[McpTarget]) -> str | None:
    if action not in ALL_ACTIONS:
        return (f"action must be one of {', '.join(ALL_ACTIONS)}. {', '.join(MCP_ACTIONS)} apply to plain MCP servers "
                "(targets {\"name\": ..., \"mcp\": true}); connect, reconnect, display and rename apply to hosted "
                "connectors; status covers both.")
    if action == "status":
        if any(t.installs() for t in mcp):
            return "status targets take only 'name' (and optional 'mcp': true), not install fields."
        return _check_accounts(action, hosted)
    if action not in MCP_ACTIONS:
        if mcp:
            return (f"'{action}' is a hosted-connector action; MCP targets ({', '.join(t.name for t in mcp)}) use "
                    f"{', '.join(MCP_ACTIONS)} or status.")
        return _check_accounts(action, hosted)
    if hosted:
        return (f"'{action}' is an MCP action: every target must carry \"mcp\": true (got hosted connector(s) "
                f"{', '.join(t[0] for t in hosted)}). Hosted connectors use connect / reconnect / status.")
    if not mcp:
        return (f"'{action}' requires 'connectors': the MCP server target(s), e.g. "
                "[{\"name\": \"linear\", \"mcp\": true}].")
    if action == "install":
        return next((e for t in mcp if (e := _check_install(t))), None)
    if any(t.installs() for t in mcp):
        return f"'{action}' applies to an existing server and does not accept install fields."
    return None


# --- status ------------------------------------------------------------------------------------------


def _state(row: Mapping[str, Any]) -> tuple[str, str | None]:
    if row.get("disabled"):
        return "disabled", "enable"
    if row.get("needs_auth"):
        return "needs_auth", "authorize"
    if row.get("connected") or row.get("status") == "lazy":
        return "connected", None
    if row.get("error"):
        return "error", "authorize" if row.get("transport") == "http" else None
    return "not_connected", None


def _status(args: Mapping[str, object], hosted: list[tuple[str, str | None, str | None]], mcp: list[McpTarget],
            ctx: ToolContext) -> str:
    kind = str(args.get("kind") or "all").strip().lower()
    if kind not in STATUS_KINDS:
        return _error(f"'kind' must be one of {', '.join(STATUS_KINDS)}.")
    state = str(args.get("state") or "").strip().lower() or None
    if state is not None and state not in STATUS_STATES:
        return _error(f"'state' must be one of {', '.join(STATUS_STATES)}.")
    query = str(args.get("query") or "").strip().lower() or None
    payload: dict[str, Any] = {}
    if kind == "hosted" or (kind == "all" and not (mcp and not hosted)):
        if not gateway.available(ctx):
            if kind == "hosted":
                return _error("Hosted connectors are not available in this session (sign in to Nous Portal). "
                              "Plain MCP servers can be checked with kind='mcp'.")
            payload["hosted_available"] = False
        else:
            try:
                listed = managed.status(gateway.Client.open(ctx), [t[0] for t in hosted], state=state, query=query)
            except gateway.Failure as exc:
                if kind == "hosted" and not mcp:
                    return _error(str(exc))
                payload["hosted_error"] = str(exc)
            else:
                payload.update(listed)
        if kind == "hosted" and not mcp:
            return json.dumps(payload, ensure_ascii=False)
    wanted = {t.name.lower() for t in mcp} or ({t[0] for t in hosted} if kind == "mcp" else set())
    rows = []
    for row in _rows(ctx):
        name = str(row["name"])
        found, next_action = _state(row)
        if (wanted and name.lower() not in wanted) or (state and found != state) or (
                query and query not in name.lower() and query not in str(row.get("transport", "")).lower()):
            continue
        entry: dict[str, Any] = {"name": name, "kind": "mcp", "transport": row.get("transport") or "unknown",
                                 "state": found, "tool_count": int(row.get("tools") or 0)}
        if next_action:
            entry["next_action"] = next_action
        if row.get("error"):
            entry["error"] = str(row["error"])
        rows.append(entry)
    payload["mcp_servers"] = rows
    payload.setdefault("hint", _STATUS_HINT)
    return json.dumps(payload, ensure_ascii=False)


def _rows(ctx: ToolContext) -> list[dict[str, Any]]:
    if ctx.mcp is not None:
        ctx.mcp.refresh(ctx.config)
        return ctx.mcp.status()
    out = []
    for name, entry in commands.servers(ctx.home).items():
        enabled = bool(entry.get("enabled", True)) and not entry.get("disabled")
        out.append({"name": name, "transport": "http" if entry.get("url") else "stdio", "connected": False,
                    "disabled": not enabled, "tools": 0})
    return out


# --- the MCP actions ---------------------------------------------------------------------------------


@dataclass(slots=True)
class _Target:
    name: str
    action: str
    state: str = "pending"
    detail: str = ""
    required_env: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)
    connect_url: str | None = None

    def snapshot(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "kind": "mcp", "action": self.action, "state": self.state}
        if self.detail:
            out["detail"] = self.detail
        if self.connect_url:
            out["connect_url"] = self.connect_url
        if self.required_env:
            out["required_env"] = self.required_env
        return {**out, **self.extra}


@dataclass(slots=True)
class _Operation:
    targets: list[_Target]
    op_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    seq: int = 0
    deadline_at: float = field(default_factory=lambda: time.time() + DEADLINE)

    def move(self, target: _Target, state: str, *, detail: str | None = None,
             fields: Mapping[str, object] | None = None) -> None:
        target.state = state
        if detail is not None:
            target.detail = detail
        target.extra.update(fields or {})
        self.seq += 1

    def result(self) -> dict[str, Any]:
        initiated = any(t.state == "initiated" for t in self.targets)
        return {"op_id": self.op_id, "seq": self.seq, "deadline_at": self.deadline_at, "settled_at": None,
                "settled_by": None, "targets": [t.snapshot() for t in self.targets],
                "status": "initiated" if initiated else "settled", "note": NO_CARD_NOTE}


def _unknown(action: str, names: Sequence[str], ctx: ToolContext) -> str | None:
    configured = sorted(commands.servers(ctx.home))
    unknown = [n for n in names if n not in configured]
    if not unknown:
        return None
    return (f"unknown MCP server(s) for {action}: {', '.join(unknown)}. {action} works for plain servers already in "
            f"mcp_servers: {', '.join(configured) or '(none configured)'}. Use action 'install' with url or command to "
            "add a new plain MCP server.")


def _headless(ctx: ToolContext) -> bool:
    return ctx.ask is None or ctx.oneshot or ctx.platform == "cron"


def _consent(action: str, name: str, launch: str, ctx: ToolContext) -> bool:
    assert ctx.ask is not None
    verb = _VERBS[action]
    reply = ctx.ask(Approval(f"{verb}: {name}", f"{launch or name}\n{verb} '{name}'", ("once", "deny")))
    return isinstance(reply, ApprovalReply) and reply.decision != "deny"


def _plan(t: McpTarget, ctx: ToolContext) -> tuple[dict[str, Any], bool, list[dict[str, Any]]]:
    existing = commands.servers(ctx.home).get(t.name)
    entry = t.entry()
    if existing is not None:
        entry = {**{k: v for k, v in existing.items() if k not in _LAUNCH_KEYS}, **entry}
    have = dict(ctx.environ)
    fields = [{"name": key, "required": not have.get(key), "secret": True, "default": "",
               "prompt": f"{key} (saved in .env; leave blank to keep)" if have.get(key) and existing is not None
               else f"Enter {key}"} for key in t.env_keys]
    return entry, existing is not None, fields


def manage_connections(args: Mapping[str, Any], ctx: ToolContext) -> str:
    action = str(args.get("action") or "status").strip().lower()
    hosted, mcp, problem = targets(args.get("connectors"))
    if problem:
        return _error(problem)
    if problem := validate(action, hosted, mcp):
        return _error(problem)
    if action == "status":
        return _status(args, hosted, mcp, ctx)
    if action not in MCP_ACTIONS:
        try:
            chosen = [managed.Target(*item) for item in hosted]
            result = managed.run(ctx, action, chosen, force=args.get("force") is True)
        except gateway.Failure as exc:
            return _error(str(exc))
        return json.dumps(result, ensure_ascii=False)
    if action != "install" and (problem := _unknown(action, [t.name for t in mcp], ctx)):
        return _error(problem)
    return _run(action, mcp, ctx)


Plan = tuple[dict[str, Any], bool, list[dict[str, Any]]]


def _run(action: str, mcp: list[McpTarget], ctx: ToolContext) -> str:
    owner = ProfileOwner.bind(ctx.home.path)
    plans = {t.name: _plan(t, ctx) for t in mcp} if action == "install" else {}
    op = _Operation([_Target(t.name, action, detail=f"Updates existing server '{t.name}'" if plans.get(
        t.name, ({}, False, []))[1] else "", required_env=list(plans[t.name][2]) if t.name in plans else [])
        for t in mcp])
    for t, target in zip(mcp, op.targets, strict=True):
        if reason := owner.problem():
            _fail(op, target, reason)
            continue
        if action == "authorize":
            _authorize(op, target, ctx)
            continue
        if _headless(ctx):
            return _error(f"Cannot run MCP '{action}' without an interactive user to approve it (Cron and headless "
                          "runs are read-only for MCP servers; use action 'status').")
        launch = commands.launch(t.entry() if action == "install" else commands.servers(ctx.home).get(t.name, {}))
        if not _consent(action, t.name, launch, ctx):
            op.move(target, "skipped", detail="Denied by user")
            continue
        if reason := owner.problem():
            _fail(op, target, reason)
        elif action == "install":
            _install(op, target, plans[t.name], ctx, owner)
        else:
            _toggle(op, target, ctx)
    return json.dumps(op.result(), ensure_ascii=False)


def _fail(op: _Operation, target: _Target, detail: str) -> None:
    op.move(target, "failed", detail=scrub(detail) or "error")


def _install(op: _Operation, target: _Target, plan: Plan, ctx: ToolContext, owner: ProfileOwner) -> None:
    entry, update, fields = plan
    assert ctx.ask is not None
    secrets: dict[str, str] = {}
    for f in fields:
        reply = ctx.ask(Secret(f["name"], f["prompt"]))
        if reason := owner.problem():
            _fail(op, target, reason)
            return
        if isinstance(reply, SecretReply) and reply.value and reply.value.strip():
            secrets[f["name"]] = reply.value
    if missing := [f["name"] for f in fields if f["required"] and f["name"] not in secrets]:
        _fail(op, target, f"Missing required credential(s): {', '.join(missing)}")
        return
    extra = {"update": True} if update else {}
    op.move(target, "initiated", detail="")
    environ = {**ctx.environ, **secrets}
    try:
        cfg = commands.parse(ctx.home, target.name, entry, environ, str(ctx.cwd))
        found = commands.probe(ctx.home, cfg, environ, str(ctx.cwd))
        if not found.ok:
            _fail(op, target, found.error)
            return
        owner.check()
        commands.store_secrets(ctx.home, secrets)
        commands.save(ctx.home, target.name, entry)
    except (commands.Refused, OSError, ValueError) as exc:
        _fail(op, target, str(exc) or type(exc).__name__)
        return
    tools, problem = _settle(ctx, target.name, secrets, wait=10.0)
    if not tools and problem is None and ctx.mcp is None:
        tools = [tool_name(target.name, name) for name, _ in found.tools]
    op.move(target, "connected", fields={"tools": tools, **extra, **({"discovery_error": problem} if problem else {})})


def _toggle(op: _Operation, target: _Target, ctx: ToolContext) -> None:
    op.move(target, "initiated", detail="")
    try:
        if target.action == "remove":
            commands.remove(ctx.home, target.name)
        else:
            commands.set_enabled(ctx.home, target.name, target.action == "enable")
    except (commands.NotConfigured, OSError, ValueError) as exc:
        _fail(op, target, str(exc))
        return
    if target.action == "enable":
        tools, problem = _settle(ctx, target.name, {}, wait=30.0)
        op.move(target, "connected", fields={"tools": tools, **({"discovery_error": problem} if problem else {})})
        return
    _settle(ctx, target.name, {}, wait=0.0)
    done = "disabled" if target.action == "disable" else "removed"
    op.move(target, "connected", fields={"tools": [], done: True})


def _settle(ctx: ToolContext, name: str, secrets: Mapping[str, str], *, wait: float) -> tuple[list[str], str | None]:
    """Reload the live servers from the file just written; the tool names once *name* is live."""
    hub: Hub | None = ctx.mcp
    if hub is None:
        return [], None

    hub.learn(secrets)
    hub.refresh(ConfigStore(ctx.home.path).load(lookup={**ctx.environ, **secrets}.get))
    conn = hub.connection(name)
    if conn is None or wait <= 0:
        return [], None
    if not conn.ensure(wait, ctx.cancel):
        return [], conn.error or ("Live MCP registration did not complete after saving configuration; retry enable "
                                  "to reload.")
    return hub.tool_names(name), None


def _authorize(op: _Operation, target: _Target, ctx: ToolContext) -> None:
    entry = commands.servers(ctx.home).get(target.name, {})
    try:
        started = sdk().authorize(ctx.home.path, target.name, str(entry.get("url") or ""), entry.get("oauth"))
    except Exception as exc:
        _fail(op, target, str(exc) or type(exc).__name__)
        return
    target.connect_url = started.url
    op.move(target, "initiated", detail="")

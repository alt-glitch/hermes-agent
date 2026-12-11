"""The session's pull requests: ``link_pull_request``, ``unlink_pull_request``,
``list_pull_requests`` and ``write_review_guide``, after T3 Code's tools of the same purpose.

The agent links each PR it opens or works on; ``hermes tern`` counts them on its PR pill and hands them
to Tern's ``prs`` plugin (github.com/alt-glitch/tern-plugins), which shows them beside the chat. Links live
in ``<HERMES_HOME>/plugin-data/hermes-tern/pull-requests.json`` under the conversation's root
session, so a compressed conversation (whose session id changes) keeps them. A subagent runs in a
session of its own; its links go to the conversation that delegated it:

    {"version": 1,
     "conversations": {ROOT: [{"host", "repository", "number", "url", "linked_at", "session_id", "cwd"}]},
     "guides": {ROOT: {"owner/repo#N": {"head_sha"?, "written_at", "summary", "stops": [...]}}},
     "aliases": {SESSION_ID: ROOT}}

A review guide is the agent's tour of one PR (``write_review_guide``): a summary, then stops with notes,
files and questions. The pane writes the conversation's guides into its list file, where the ``prs``
plugin shows a Guide tab; the format is that plugin's (``prs/README.md`` § List files).

Nothing here or in the frontend calls GitHub: a link is the URL's host, repository and number.

The frontend reads a conversation's links with ``plugin.call {plugin: "hermes-tern", method:
"pull_requests.linked", session}``, which answers ``{"linked": [...]}`` like ``list_pull_requests``. When a
link tool changes the list, the panes that show the conversation get the event ``pull_requests.changed``
(``plugin.event``) and read it again: a subagent links from a session of its own, so the parent's pane
sees no tool result for it.

The tools' schemas are data in ``schemas/*.json``; plugin.toml names each tool's handler here.

A link may name only github.com or a GitHub Enterprise host the user listed in the plugin's
``enterprise_hosts`` setting (``plugins.entries.hermes-tern.settings.enterprise_hosts``): the host
comes from the model, so a link to any other host is refused.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import tempfile
import time
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

from hermes_plugin import Plugin, PromptFacts, RpcCall, RpcError, Sessions, ToolCall, ToolError

logger = logging.getLogger(__name__)

PLUGIN = "hermes-tern"
TOOLSET = "hermes-tern"
FILE = "pull-requests.json"
# The plugin RPC method that reads a conversation's links, and the session event that says they changed.
LINKED_METHOD = "pull_requests.linked"
CHANGED_EVENT = "pull_requests.changed"

GITHUB = "github.com"
# The plugin setting that lists the GitHub Enterprise hosts whose PRs the agent may link.
CONFIG_KEY = "enterprise_hosts"
CONFIG_PATH = f"plugins.entries.{PLUGIN}.settings.{CONFIG_KEY}"
# A send of CHANGED_EVENT to one session (True when a pane got it).
Tell = Callable[[str], bool]

# T3 Code's parseChangeRequestUrl (packages/shared/src/changeRequestUrl.ts) for GitHub.
_PATH = re.compile(r"^/([^/]+/[^/]+)/pull/(\d+)(?:/|$)")
_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
# One DNS label, ASCII only: an IDN host must be given in its punycode (xn--) form.
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_PORT = re.compile(r"[1-9][0-9]{0,4}")
# A last label that a URL parser reads as an IPv4 number (WHATWG's "ends in a number").
_NUMERIC = re.compile(r"[0-9]+|0x[0-9a-f]*")

PROMPT = """<pull_request_linking>
Use link_pull_request to register every pull request you create or work on in this session. Call it with the full PR URL right after you create a PR or start work on an existing PR. For a stack, call it for every layer, not only the current branch or the top PR. This applies when you create or update PRs through gh, gh stack, another CLI, or the API: those operations do not register the PR. Linking an already-linked PR is safe. The linked PRs show beside the chat in hermes tern. Before you finish PR work, call list_pull_requests and link any PR from your work that is missing. Do not link unrelated PRs that are mentioned only as background. If a link call fails, report the failure instead of saying the PR is linked.
When the user asks you to guide them through a pull request, read it first (gh pr view, gh pr diff), then call write_review_guide with its head commit and the stops in reading order. The guide opens in the PR's Guide tab beside the chat; do not repeat it in your reply.
</pull_request_linking>"""

# What a guide may hold; the plugin draws every stop, so the model cannot flood the pane.
MAX_STOPS, MAX_FILES, MAX_QUESTIONS = 20, 20, 5
MAX_TITLE, MAX_TEXT, MAX_LINE = 200, 8000, 500
_SHA = re.compile(r"^[0-9a-f]{7,40}$")

class TargetError(ValueError):
    pass


def normalize_host(raw: Any) -> str | None:
    """``raw`` as tern compares hosts: lower case, one trailing dot dropped, ``name`` or
    ``name:port``. None for anything else: userinfo, a path, an IP literal, a non-ASCII or empty
    label, a bad port."""
    if not isinstance(raw, str):
        return None
    host = raw.strip().lower()
    name, colon, port = host.rpartition(":") if ":" in host else (host, "", "")
    if colon and (not _PORT.fullmatch(port) or int(port) > 65535):
        return None
    if name.endswith("."):
        name = name[:-1]
    labels = name.split(".")
    if not name or len(name) > 253 or not all(_LABEL.fullmatch(label) for label in labels):
        return None
    if _NUMERIC.fullmatch(labels[-1]):
        return None
    return f"{name}:{port}" if colon else name


def enterprise_hosts(raw: Any) -> list[str]:
    """The GitHub Enterprise hosts in ``raw``, the plugin's ``enterprise_hosts`` setting (a list, or
    one comma-separated string), normalised. An entry that is not a plain host is dropped, and so is
    github.com, which is always allowed."""
    if isinstance(raw, str):
        raw = [part for part in re.split(r"[,\s]+", raw) if part]
    if not isinstance(raw, (list, tuple)):
        return []
    hosts: list[str] = []
    for item in raw:
        host = normalize_host(item)
        if host is None:
            logger.warning("hermes-tern: ignoring %r in %s: not a plain host name", item, CONFIG_PATH)
        elif host != GITHUB and host not in hosts:
            hosts.append(host)
    return hosts


def _untrusted(host: str) -> TargetError:
    return TargetError(
        f"{host} is not a GitHub host tern trusts. tern links pull requests from github.com and from the "
        f"GitHub Enterprise hosts the user lists in the plugin setting {CONFIG_PATH}. If the user trusts "
        f"{host}, they can add it there; do not add it yourself.")


def _plain_repository(repository: str) -> bool:
    return bool(_REPO.match(repository)) and not {".", ".."} & set(repository.split("/"))


def parse_target(args: dict[str, Any], trusted: Collection[str] | None = ()) -> dict[str, Any]:
    """``{host, repository, number, url}`` from a PR URL, or from repository + number (+ host).
    The host must be github.com or one of the ``trusted`` enterprise hosts. ``trusted=None`` (unlink)
    takes any plain host, so a link stored before hosts were checked can still be removed."""
    url = str(args.get("url") or "").strip()
    if url:
        from urllib.parse import urlsplit

        parsed = urlsplit(url if "://" in url else f"https://{url}")
        # netloc, not hostname: hostname drops userinfo and the port without a word.
        host = normalize_host(parsed.netloc) if parsed.scheme.lower() in ("http", "https") else None
        match = _PATH.match(parsed.path or "")
        repository = match.group(1).lower() if match else ""
        if not host or not match or not _plain_repository(repository):
            raise TargetError("This is not a GitHub pull request URL (https://github.com/owner/repo/pull/123). "
                              "Pass repository and number instead.")
        number = int(match.group(2))
    else:
        repository = str(args.get("repository") or "").strip().lower()
        number = args.get("number")
        raw_host = str(args.get("host") or GITHUB)
        if not repository or not isinstance(number, int) or isinstance(number, bool) or number < 1:
            raise TargetError("Pass the PR url, or repository (owner/repo) and number.")
        if not _plain_repository(repository):
            raise TargetError(f"repository must be owner/repo, not {repository!r}.")
        host = normalize_host(raw_host)
        if not host:
            raise TargetError(f"host must be a plain host name such as github.com, not {raw_host!r}.")
    if trusted is not None and host != GITHUB and host not in trusted:
        raise _untrusted(host)
    return {"host": host, "repository": repository, "number": number,
            "url": f"https://{host}/{repository}/pull/{number}"}


def _key(link: dict[str, Any]) -> str:
    # Normalised: a link stored before hosts were (`GitHub.com.`, `github.evil.com.`) still matches.
    host = normalize_host(link["host"]) or link["host"]
    return f"{host}/{str(link['repository']).lower()}#{link['number']}"


# ── Storage ────────────────────────────────────────────────────────────────────────────────────


def guide_key(link: dict[str, Any]) -> str:
    """``owner/repo#N`` in lower case: the key the list file's ``guides`` and ``selected`` use."""
    return f"{str(link['repository']).lower()}#{link['number']}"


def _text(value: Any, limit: int, what: str, *, required: bool = False) -> str:
    if not isinstance(value, str):
        raise TargetError(f"{what} must be a string.")
    text = value.strip()
    if required and not text:
        raise TargetError(f"{what} is empty.")
    return text[:limit]


def _lines(value: Any, limit: int, what: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise TargetError(f"{what} must be a list of strings.")
    return [line for line in (_text(v, MAX_LINE, what) for v in value) if line][:limit]


def parse_guide(args: dict[str, Any]) -> dict[str, Any]:
    """The guide ``write_review_guide`` stores, from its arguments: trimmed, capped, typed."""
    stops = args.get("stops")
    if not isinstance(stops, list) or not stops:
        raise TargetError("stops must be a non-empty list.")
    if len(stops) > MAX_STOPS:
        raise TargetError(f"A guide has at most {MAX_STOPS} stops.")
    parsed = []
    for i, stop in enumerate(stops, 1):
        if not isinstance(stop, dict):
            raise TargetError(f"stop {i} must be an object.")
        parsed.append({
            "title": _text(stop.get("title"), MAX_TITLE, f"stop {i} title", required=True),
            "notes": _text(stop.get("notes", ""), MAX_TEXT, f"stop {i} notes"),
            "files": _lines(stop.get("files"), MAX_FILES, f"stop {i} files"),
            "questions": _lines(stop.get("questions"), MAX_QUESTIONS, f"stop {i} questions"),
        })
    guide: dict[str, Any] = {"written_at": int(time.time()), "summary": _text(args.get("summary", ""), MAX_TEXT, "summary"),
                             "stops": parsed}
    sha = str(args.get("head_sha") or "").strip().lower()
    if sha:
        if not _SHA.match(sha):
            raise TargetError("head_sha must be a commit hash (7 to 40 hex characters).")
        guide["head_sha"] = sha
    return guide


def data_file(plugin: Plugin) -> Path:
    return plugin.data_dir / FILE


@contextlib.contextmanager
def _locked(path: Path):
    """An exclusive lock on ``path``'s ``.lock`` file across processes (several panes and the gateway)."""
    lock = path.with_suffix(".lock")
    with open(lock, "a+") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("version", 1)
    data.setdefault("conversations", {})
    data.setdefault("guides", {})
    data.setdefault("aliases", {})
    return data


def _write(path: Path, data: dict[str, Any]) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".pull-requests.", suffix=".json")
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(data, handle, indent=1)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _conversation(sessions: Sessions, data: dict[str, Any], session_id: str) -> str:
    """The root the session's links live under (a subagent's: its delegator's); records every id of
    that lineage, and the subagent's own, as an alias."""
    lineage = list(sessions.lineage(sessions.delegator(session_id) if session_id else session_id))
    aliases = data["aliases"]
    root = next((aliases[i] for i in lineage if i in aliases), lineage[0] if lineage else "")
    for i in dict.fromkeys([*lineage, session_id]):
        if i and root:
            aliases[i] = root
    return root


def _public(links: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: link[k] for k in ("url", "repository", "number", "host")} for link in links]


def _state(data: dict[str, Any], root: str) -> dict[str, Any]:
    """What every link tool and the RPC answer: the conversation's links, oldest first, and its guides."""
    return {"linked": _public(data["conversations"].get(root, [])), "guides": data["guides"].get(root, {})}


def _linked(plugin: Plugin, session_id: str) -> dict[str, Any]:
    """Session ``session_id``'s conversation's links and guides."""
    if not session_id:
        return {"linked": [], "guides": {}}
    path = data_file(plugin)
    with _locked(path):
        data = _read(path)
        return _state(data, _conversation(plugin.sessions, data, session_id))


def _tell_viewers(tell: Tell, data: dict[str, Any], root: str) -> None:
    """Tells the panes that show conversation ``root`` that its links changed. The live session is
    one of the conversation's ids (the root, or a later id compression gave it), so each is tried,
    the root first, until one has viewers."""
    if not root:
        return
    for sid in [root, *(i for i, r in data["aliases"].items() if r == root and i != root)]:
        try:
            if tell(sid):
                return
        except Exception:
            logger.debug("hermes-tern: links of %s changed, not told to %s", root, sid, exc_info=True)


# ── Handlers ───────────────────────────────────────────────────────────────────────────────────


def _hosts(plugin: Plugin) -> list[str]:
    """The enterprise hosts the user lists now: read on each call, so a changed setting applies to the next link."""
    return enterprise_hosts(plugin.settings.get(CONFIG_KEY))


def _tell(plugin: Plugin) -> Tell:
    return lambda session_id: plugin.emit(session_id, CHANGED_EVENT, {})


def _target(args: dict[str, Any], trusted: Collection[str] | None) -> dict[str, Any]:
    try:
        return parse_target(args or {}, trusted)
    except TargetError as error:
        raise ToolError(str(error)) from None


def link_pull_request(args: dict[str, Any], call: ToolCall) -> dict[str, Any]:
    plugin = call.plugin
    target = _target(args, _hosts(plugin))
    if not call.session_id:
        raise ToolError("No session to link the pull request to.")
    path = data_file(plugin)
    with _locked(path):
        data = _read(path)
        root = _conversation(plugin.sessions, data, call.session_id)
        links = data["conversations"].setdefault(root, [])
        already = any(_key(link) == _key(target) for link in links)
        if not already:
            links.append({**target, "linked_at": time.time(), "session_id": call.session_id, "cwd": str(call.cwd)})
        _write(path, data)
    if not already:
        _tell_viewers(_tell(plugin), data, root)
    return {**target, "already_linked": already, **_state(data, root)}


def unlink_pull_request(args: dict[str, Any], call: ToolCall) -> dict[str, Any]:
    plugin = call.plugin
    target = _target(args, None)
    path = data_file(plugin)
    with _locked(path):
        data = _read(path)
        root = _conversation(plugin.sessions, data, call.session_id)
        links = data["conversations"].get(root, [])
        kept = [link for link in links if _key(link) != _key(target)]
        was = len(kept) != len(links)
        if was:
            data["conversations"][root] = kept
            data["guides"].get(root, {}).pop(guide_key(target), None)
        _write(path, data)
    if was:
        _tell_viewers(_tell(plugin), data, root)
    return {**target, "was_linked": was, **_state(data, root)}


def list_pull_requests(_args: dict[str, Any], call: ToolCall) -> dict[str, Any]:
    return _linked(call.plugin, call.session_id)


def write_review_guide(args: dict[str, Any], call: ToolCall) -> dict[str, Any]:
    plugin = call.plugin
    target = _target(args, _hosts(plugin))
    try:
        guide = parse_guide(args or {})
    except TargetError as error:
        raise ToolError(str(error)) from None
    if not call.session_id:
        raise ToolError("No session to write the guide for.")
    path = data_file(plugin)
    with _locked(path):
        data = _read(path)
        root = _conversation(plugin.sessions, data, call.session_id)
        links = data["conversations"].setdefault(root, [])
        if not any(_key(link) == _key(target) for link in links):
            links.append({**target, "linked_at": time.time(), "session_id": call.session_id, "cwd": str(call.cwd)})
        data["guides"].setdefault(root, {})[guide_key(target)] = guide
        _write(path, data)
    _tell_viewers(_tell(plugin), data, root)
    return {**target, "written": guide_key(target), "stops": len(guide["stops"]), **_state(data, root)}


def linked(_params: dict, call: RpcCall) -> dict[str, Any]:
    """The RPC method: the links and guides of the calling session's conversation."""
    if not call.session_id:
        raise RpcError("pull_requests.linked needs the session whose links it reads")
    return _linked(call.plugin, call.session_id)


def prompt(facts: PromptFacts, plugin: Plugin) -> str:
    """The prompt section that tells the agent to link the pull requests it works on."""
    return PROMPT

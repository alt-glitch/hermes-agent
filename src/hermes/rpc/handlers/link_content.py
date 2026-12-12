"""Only small, displayable parts of a GitHub or Linear response cross the wire."""

import re

from hermes.rpc.links import LinkPreview, LinkRef
from hermes.rpc.server import Fail


def _record(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str:
    return value[:1024].strip() if isinstance(value, str) else ""


def _count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value < 2**53 else None


def _color(value: object) -> str:
    text = _text(value)
    return text if re.fullmatch(r"#(?:[0-9a-fA-F]{3}){1,2}", text) else ""


def excerpt(body: object) -> str:
    # Only a bounded prefix, including on unclosed comments, images and links.
    # Do not expose a template comment when the cut lands before its end.
    if not isinstance(body, str):
        return ""
    text = re.sub(r"<!--.*?(?:-->|\Z)", " ", body[:8192], flags=re.DOTALL)
    text = re.sub(r"!?\[([^\]\n]{0,256})\]\([^\s)]{0,512}\)",
                  lambda match: "" if match[0].startswith("!") else match[1], text)
    text = re.sub(r"</?[A-Za-z][^>]{0,256}>|^ {0,3}#{1,6}(?:[ \t].*)?$", " ", text, flags=re.MULTILINE)
    text = " ".join(text.replace("**", "").replace("__", "").replace("`", "").split())
    if len(text) <= 280:
        return text
    return (text[:280].rsplit(" ", 1)[0].rstrip(" ,;:.-") or text[:280]) + "…"


def github(data: object) -> LinkPreview:
    pull = _record(data)
    title = _text(pull.get("title"))
    if not title:
        raise Fail("busy", "GitHub did not return a pull request.")
    if pull.get("merged") or pull.get("merged_at"):
        state = "merged"
    elif pull.get("state") == "closed":
        state = "closed"
    else:
        state = "draft" if pull.get("draft") else "open"
    base = _record(pull.get("base"))
    return LinkPreview(
        state=state, title=title, person=_text(_record(pull.get("user")).get("login")),
        excerpt=excerpt(pull.get("body")), updated_at=_text(pull.get("updated_at")),
        private=_record(base.get("repo")).get("private") is True,
        base=_text(base.get("ref")), head=_text(_record(pull.get("head")).get("ref")),
        additions=_count(pull.get("additions")), deletions=_count(pull.get("deletions")),
        changed_files=_count(pull.get("changed_files")),
    )


def linear(ref: LinkRef, payload: object) -> LinkPreview:
    response = _record(payload)
    errors = response.get("errors")
    if errors:
        for error in errors if isinstance(errors, list) else ():
            code = _record(_record(error).get("extensions")).get("code")
            message = _text(_record(error).get("message")).lower()
            if code == "RATELIMITED" or "rate limit" in message:
                raise Fail("busy", "Linear rate limit reached.", limited=True)
            if code in ("UNAUTHENTICATED", "AUTHENTICATION_ERROR", "FORBIDDEN", "NOT_FOUND") or (
                    "authentication" in message or "not found" in message or "could not find" in message):
                raise Fail("not_found", "No access to this issue.", credentials=True)
        raise Fail("busy", "Linear is unavailable.")
    data = _record(response.get("data"))
    org = _record(data.get("organization"))
    issue = _record(data.get("issue"))
    # Identical identifiers can belong to different Linear workspaces. Check
    # the authenticated organization even if the issue looks complete.
    if _text(org.get("urlKey")).lower() != ref.scope:
        raise Fail("not_found", "No matching issue in this workspace.", credentials=True)
    if _text(issue.get("identifier")).upper() != ref.identifier:
        raise Fail("not_found", "No matching issue in this workspace.")
    state = _record(issue.get("state"))
    kind = _text(state.get("type"))
    if kind not in ("triage", "backlog", "unstarted", "started", "completed", "canceled"):
        kind = "unstarted"
    assignee = _record(issue.get("assignee"))
    labels = _record(issue.get("labels")).get("nodes")
    tags = {}
    if isinstance(labels, list):
        for label in labels[:3]:
            if name := _text(_record(label).get("name")):
                tags[name] = _color(_record(label).get("color"))
    return LinkPreview(
        title=_text(issue.get("title")), state=kind, state_name=_text(state.get("name")),
        color=_color(state.get("color")), priority=_text(issue.get("priorityLabel")),
        person=_text(assignee.get("name")) or _text(assignee.get("displayName")),
        excerpt=excerpt(issue.get("description")), updated_at=_text(issue.get("updatedAt")),
        team=_text(_record(issue.get("team")).get("name")),
        project=_text(_record(issue.get("project")).get("name")), labels=tags,
    )

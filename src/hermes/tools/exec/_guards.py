"""What the terminal refuses to run in the foreground, and the one `&` it runs in the background.

A foreground command that detaches itself (`nohup`, `setsid`, `disown`, an inline `&`) or starts a
long-lived server would hold the call or escape tracking, so it is refused with the call to make
instead. A command whose only backgrounding is one trailing `&` is unambiguous: it runs as
`background=true` without the `&`. Quoted text never counts."""
from __future__ import annotations

import re

_WRAPPERS = re.compile(r"(?:^|[;&|]\s*|&&\s*|\|\|\s*|\$\(\s*)(?:nohup|disown|setsid)\b", re.IGNORECASE | re.MULTILINE)
_INLINE_AMP = re.compile(r"\s&\s")
_TRAILING_AMP = re.compile(r"\s&\s*(?:#.*)?$")
_TRAILING_AMP_ONLY = re.compile(r"\s&\s*$")
_NOT_BACKGROUND_AMP = re.compile(r"&&|\d*[<>]&(?:\d+|-)?|&>>?|\|&")
_SUBSTITUTIONS = ("$(", "`", "<(", ">(")
_SERVERS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:dev|start|serve|watch)\b", r"\bdocker\s+compose\s+up\b",
    r"\bnext\s+dev\b", r"\bvite(?:\s|$)", r"\bnodemon\b", r"\buvicorn\b", r"\bgunicorn\b",
    r"\bpython(?:3)?\s+-m\s+http\.server\b"))
_SEGMENTS = re.compile(r"[;&|\n]+")
_FD_REDIRECT = re.compile(r"(?<!\d)\d*[<>]&(?:\d+|-)?|&>>?")
_DATA = frozenset((
    "echo", "printf", "cat", "ls", "ll", "dir", "type", "grep", "egrep", "fgrep", "rg", "ag", "ack", "head", "wc",
    "stat", "du", "df", "file", "which", "whereis", "whence", "rm", "rmdir", "mkdir", "cp", "mv", "ln", "touch",
    "chmod", "chown", "cd", "pushd", "test", "[", "sed", "awk", "sort", "uniq", "cut", "tr", "jq", "yq", "tree",
    "basename", "dirname", "realpath", "readlink", "diff", "cmp", "tar", "zip", "unzip", "fd", "find", "locate",
    "pgrep", "ps", "lsof", "curl", "wget", "git", "export", "unset", "column", "nl", "base64", "xxd", "od", "fold",
    "paste", "tac", "rev", "comm", "md5sum", "sha256sum", "shasum", "true", "false", "done", "fi", "esac"
))
_PACKAGE_TOOLS = frozenset((
    "npm", "pnpm", "yarn", "bun", "pip", "pip3", "uv", "poetry", "pdm", "pipx", "brew", "apt", "apt-get", "apk",
    "dnf", "conda", "cargo", "gem"
))
_PACKAGE_DATA = frozenset((
    "install", "i", "add", "update", "up", "upgrade", "remove", "rm", "uninstall", "ls", "list", "view", "info",
    "show", "why", "outdated", "audit", "ci", "pkg", "search", "freeze", "download", "sync", "lock"
))
_PREFIXES = frozenset({"time", "then", "do", "else", "elif", "if", "while", "until", "!", "env", "sudo", "command"})
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")

WRAPPER_GUIDANCE = (
    "Foreground command uses shell-level background wrappers (nohup/disown/setsid). Re-send WITHOUT the wrapper as "
    "terminal(command=\"<cmd>\", background=true, notify_on_complete=true) so Hermes tracks the process, then run "
    "readiness checks and tests in separate commands.")
AMP_GUIDANCE = (
    "Foreground command uses '&' backgrounding. Re-send WITHOUT the '&' as terminal(command=\"<cmd>\", "
    "background=true) — add notify_on_complete=true for bounded jobs — then run health checks and tests in "
    "follow-up terminal calls.")
SERVER_GUIDANCE = (
    "This foreground command appears to start a long-lived server/watch process. Run it with background=true, verify "
    "readiness (health endpoint/log signal), then execute tests in a separate command.")


def unquoted(command: str) -> str:
    text = re.sub(r"'[^']*'", "''", command)
    text = re.sub(r'"(?:[^"\\]|\\.)*"', '""', text)
    return re.sub(r"`[^`]*`", "``", text)


def _informational(command: str) -> bool:
    words = " ".join(command.lower().split())
    return " --help" in words or words.endswith(" -h") or " --version" in words or words.endswith(" -v")


def _word(tokens: list[str]) -> tuple[str, list[str]]:
    i = 0
    while i < len(tokens):
        word = tokens[i].lstrip("({").lower().rsplit("/", 1)[-1]
        if word and word not in _PREFIXES and not _ASSIGNMENT.match(tokens[i]) and not tokens[i].startswith("-"):
            return word, tokens[i + 1:]
        i += 1
    return "", []


def _excused(segment: str) -> bool:
    """A segment that only mentions a server: its command treats arguments as data, or it is a
    server command's bounded form (`vite build`, `gunicorn --check-config`, `docker compose up -d`)."""
    if any(m in segment for m in _SUBSTITUTIONS):
        return False
    tokens = segment.rstrip(")} \t").split()
    word, args = _word(tokens)
    lowered = [a.lower() for a in args]
    if word == "vite":
        return lowered[:1] in (["build"], ["optimize"]) and not {"-w", "--watch"} & set(lowered)
    if word == "gunicorn":
        return "--check-config" in lowered
    if word == "docker" and lowered[:2] == ["compose", "up"]:
        return bool({"-d", "--detach"} & set(lowered))
    if word in _PACKAGE_TOOLS:
        rest = lowered[1:] if lowered[:1] == ["pip"] else lowered
        rest = [a for a in rest if not a.startswith("-")]
        return rest[:1] != [] and rest[0] in _PACKAGE_DATA
    if word == "tail":
        return not {"-f", "-F", "--follow"} & set(lowered)
    return word in _DATA


def _starts_server(text: str) -> bool:
    if not any(p.search(text) for p in _SERVERS):
        return False
    segments = _SEGMENTS.split(_FD_REDIRECT.sub(" ", text))
    return any(any(p.search(s) for p in _SERVERS) and not _excused(s) for s in segments)


def foreground_guidance(command: str) -> str | None:
    """Why *command* must not run in the foreground, as the call to make instead; else None."""
    if _informational(command):
        return None
    text = unquoted(command)
    if _WRAPPERS.search(text):
        return WRAPPER_GUIDANCE
    if _INLINE_AMP.search(text) or _TRAILING_AMP.search(text):
        return AMP_GUIDANCE
    return SERVER_GUIDANCE if _starts_server(text) else None


def trailing_amp(command: str) -> str | None:
    """*command* without its trailing `&` when that `&` is its only backgrounding, else None."""
    if _informational(command) or any(m in command for m in _SUBSTITUTIONS):
        return None
    text = unquoted(command)
    if not _TRAILING_AMP_ONLY.search(text) or not command.rstrip().endswith("&"):
        return None
    body = text.rstrip()[:-1]
    if any(c in body for c in "\n\r;#") or _WRAPPERS.search(body) or "&" in _NOT_BACKGROUND_AMP.sub("", body):
        return None
    stripped = command.rstrip()[:-1]
    end = len(stripped)
    while end and stripped[end - 1].isspace():
        slashes = len(stripped[:end - 1]) - len(stripped[:end - 1].rstrip("\\"))
        if slashes % 2:
            break
        end -= 1
    return stripped[:end] if stripped[:end].strip() else None

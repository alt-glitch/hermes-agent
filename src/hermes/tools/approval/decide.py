"""`decide`: what the gate does with one request, as a pure function of the request, the policy
and the grants. The order is main's and nothing reorders it:

1. a sandbox that cannot touch the host: only the user's `approvals.deny` rules apply;
2. floors nothing overrides: hardline commands, deleting Hermes's own runtime, `sudo -S` without
   SUDO_PASSWORD, `approvals.deny`;
3. yolo or `approvals.mode: off` allow (a command the scan could not read to the end is refused);
4. a `command_allowlist` entry naming this exact command (or a glob over it) allows;
5. nobody to ask: each unattended context's `approvals.<ctx>_mode` decides, else allow;
6. findings every earlier answer covers allow, with a note saying which answer;
7. otherwise ask (the guardian first when `approvals.mode: smart`).
"""

import enum
import fnmatch
from dataclasses import dataclass
from typing import Literal, NamedTuple

from hermes.tools.approval import detect
from hermes.tools.approval import texts as text
from hermes.tools.approval.policy import Mode, Policy
from hermes.tools.registry.types import DeniedBy


class Kind(enum.Enum):
    COMMAND = "command"
    CODE = "code"


@dataclass(frozen=True, slots=True)
class Request:
    """What a call asks to run. `isolated`: the backend cannot touch the host."""

    kind: Kind
    text: str
    isolated: bool = False


@dataclass(frozen=True, slots=True)
class Allow:
    note: str | None = None            # why a flagged request runs (the result's `approval` note)


@dataclass(frozen=True, slots=True)
class Block:
    message: str
    outcome: str | None = None         # denied | timeout | cancelled | blocked: adds a summary for the user
    hardline: bool = False
    by: DeniedBy = "policy"            # who refused: a rule unless a person, the clock or a hard line did


@dataclass(frozen=True, slots=True)
class Ask:
    keys: tuple[str, ...]              # what a session/always answer grants
    description: str
    one_shot: bool                     # only once/deny may be offered and nothing is remembered
    smart: bool                        # the guardian is consulted first


Decision = Allow | Block | Ask

# Where the user can see execute_code's script themselves: main asks only on chat surfaces.
LOCAL_VIEWERS = frozenset({"cli", "tui", "desktop", "acp"})


def decide(request: Request, policy: Policy, session_keys: frozenset[str], *, platform: str = "cli") -> Decision:
    if request.kind is Kind.CODE:
        return _decide_code(policy, session_keys, platform)
    return assess(request.text, policy, session_keys, isolated=request.isolated).decision


class Assessment(NamedTuple):
    """The first decisive guard and its evidence, shared by the live gate and the CLI preview."""

    decision: Decision
    source: Literal["isolated", "hardline", "sudo", "deny", "unreadable", "incomplete", "bypass",
                    "allowlist", "unattended", "granted", "clear", "prompt"]
    rule: str = ""


def assess(command: str, policy: Policy, session_keys: frozenset[str], *, isolated: bool) -> Assessment:
    if isolated:
        return _deny_rule(command, policy) or Assessment(Allow(), "isolated")
    scan = detect.scan(command, protected=policy.protected, context=policy.context)
    if floor := _floor(command, scan, policy):
        return floor
    unread = not scan.complete
    if policy.yolo or policy.mode is Mode.OFF:
        if unread:
            return Assessment(_unread_block(text.NO_REVIEWER_BYPASS), "incomplete", text.SCAN_INCOMPLETE)
        return Assessment(Allow(), "bypass")
    if not unread and (rule := allowlist_entry(command, policy.allowlist)) is not None:
        findings = _findings(scan)
        note = _note([(k, "allowlist", rule) for k in findings], "; ".join(findings)) if findings else None
        return Assessment(Allow(note), "allowlist", rule)
    if not policy.human:
        return Assessment(_unattended(scan, policy, unread), "unattended")
    findings = _findings(scan)
    scopes = {key: scope(key, policy, session_keys) for key in findings}
    pending = tuple(key for key in findings if scopes[key] is None)
    if not pending:
        if not findings:
            return Assessment(Allow(), "clear")
        note = _note([(k, scopes[k] or "", "") for k in findings], "; ".join(findings))
        return Assessment(Allow(note), "granted")
    ask = Ask(pending, "; ".join(pending), one_shot=text.SCAN_INCOMPLETE in pending,
              smart=policy.mode is Mode.SMART and not unread and text.SCAN_INCOMPLETE not in pending)
    return Assessment(ask, "prompt", ask.description)


def _floor(command: str, scan: detect.Scan, policy: Policy) -> Assessment | None:
    if (hit := scan.hardline) is not None:
        return Assessment(Block(_hardline_message(hit.key), hardline=True, by="hard_block"), "hardline", hit.key)
    if not policy.sudo_password and detect.sudo_reads_stdin(command, context=policy.context):
        rule = "sudo password piped via stdin (sudo -S) without SUDO_PASSWORD configured"
        return Assessment(Block(text.SUDO_STDIN.format(description=rule)), "sudo", rule)
    return _deny_rule(command, policy)


def _hardline_message(description: str) -> str:
    message = text.HARDLINE.format(description=description)
    if description in (text.PARSER_LIMIT, text.MALFORMED_EXEC) or description.endswith(text.FALLBACK_SUFFIX):
        message += text.RECOVERY + text.RECOVERY_STEPS
    return message


def _deny_rule(command: str, policy: Policy) -> Assessment | None:
    """`approvals.deny`: case-insensitive globs over the command and each command it runs."""
    if not policy.deny_readable:
        rule = "approvals.deny rules could not be read (config.yaml is unreadable or invalid)"
        return Assessment(Block(f"BLOCKED: {rule}. Check the file with `hermes config check`."), "unreadable", rule)
    if not policy.deny:
        return None
    candidates = {command.lower().strip(),
                  *(c.lower().strip() for c in detect.commands(command, context=policy.context))}
    for pattern in policy.deny:
        if any(fnmatch.fnmatchcase(c, pattern.lower()) for c in candidates):
            return Assessment(Block(text.USER_DENY.format(pattern=pattern)), "deny", pattern)
    return None


def _unread_block(why: str) -> Block:
    return Block(text.SCAN_INCOMPLETE_BLOCK.format(why=why))


def _findings(scan: detect.Scan) -> tuple[str, ...]:
    """Keys that each need consent: the first finding, every content rule, and "could not read it
    all" for a scan that stopped early (so a grant for the first finding cannot run the rest)."""
    keys: list[str] = []
    if scan.primary is not None:
        keys.append(scan.primary.key)
        keys += [f.key for f in scan.content if f.key not in keys]
    if not scan.complete and text.SCAN_INCOMPLETE not in keys:
        keys.append(text.SCAN_INCOMPLETE)
    return tuple(keys)


def scope(key: str, policy: Policy, session_keys: frozenset[str]) -> str | None:
    """'permanent', 'session' or None. The scan-incomplete key is never remembered."""
    if key == text.SCAN_INCOMPLETE:
        return None
    if any(key == entry or detect.canonical_key(entry) == key for entry in policy.allowlist):
        return "permanent"
    return "session" if key in session_keys else None


def _unattended(scan: detect.Scan, policy: Policy, unread: bool) -> Decision:
    if unread:
        return _unread_block(text.NO_REVIEWER_PRESENT)
    pending = tuple(k for k in _findings(scan) if scope(k, policy, frozenset()) is None)
    for ctx in policy.unattended:
        if not ctx.approve and pending:
            return Block(ctx.block_message(f"Command flagged as dangerous ({'; '.join(pending)})"))
    if policy.stranded and pending:
        return Block(text.STRANDED.format(noun="command"), outcome="notify_failed")
    return Allow()


def _decide_code(policy: Policy, session_keys: frozenset[str], platform: str) -> Decision:
    """execute_code: the whole script is one request, asked about only where a chat shows it."""
    if policy.yolo or policy.mode is Mode.OFF:
        return Allow()
    contexts = [c for c in policy.unattended if not (c.name == "unattended" and policy.human)]
    if denial := next((c for c in contexts if not c.approve), None):
        clause = denial.clause[0].upper() + denial.clause[1:]
        return Block(text.EXEC_BLOCKED.format(clause=clause, key=denial.key, trust=denial.trust), outcome="blocked")
    if policy.stranded and platform not in LOCAL_VIEWERS:
        return Block(text.STRANDED.format(noun="code"), outcome="notify_failed")
    if contexts or not policy.human or platform in LOCAL_VIEWERS:
        return Allow()
    if "execute_code" in session_keys or "execute_code" in policy.allowlist:
        return Allow()
    return Ask(("execute_code",), text.EXECUTE_CODE, one_shot=False, smart=policy.mode is Mode.SMART)


def _note(entries: list[tuple[str, str, str]], flagged: str) -> str:
    """Why a flagged command ran without a prompt, naming each earlier answer once."""
    reasons: list[str] = []
    for key, where, rule in entries:
        phrase = text.SCOPE_PHRASES[where].format(rule=rule)
        if len(entries) > 1:
            phrase = f"{key}: {phrase}"
        if phrase not in reasons:
            reasons.append(phrase)
    return f"Command was flagged ({flagged}) and auto-approved by {'; '.join(reasons)}."


# --- the allowlist's own command-text entries ------------------------------------------------

_CONTROL = frozenset("\n\r;&|<>`$()")
# Builtins that evaluate an operand as an array subscript, so quoted text in it runs.
_SUBSCRIPT_BUILTINS = frozenset({"test", "[", "[[", "printf", "unset", "read", "declare", "typeset", "local", "let"})


def allowlist_entry(command: str, allowlist: frozenset[str]) -> str | None:
    """The `command_allowlist` entry equal to *command* or a glob matching it. Only a single
    plain command qualifies: an entry for `make build` must not wave through `make build; rm -rf ~`."""
    command = command.strip()
    if not command or not _plain(command):
        return None
    for entry in sorted(allowlist):
        entry = entry.strip()
        if entry and (command == entry or (any(ch in entry for ch in "*?[") and fnmatch.fnmatchcase(command, entry))):
            return entry
    return None


def _plain(command: str) -> bool:
    """No shell operator, substitution or expansion outside quotes; nothing expands inside double
    quotes; quotes balanced; and no quoted control character when the command hands quoted text
    to another interpreter (`-c`, `-e`) or expands parameters or braces."""
    quote: str | None = None
    quoted_control = expands = False
    i = 0
    while i < len(command):
        ch = command[i]
        if ch == "\\" and quote != "'":
            quoted_control |= command[i + 1:i + 2] in _CONTROL
            i += 2
            continue
        if quote is not None:
            if ch == quote:
                quote = None
            elif quote == '"' and ch in "`$":
                return False
            elif ch in _CONTROL:
                quoted_control = True
        elif ch in "'\"":
            quote = ch
        elif ch == "$" and command[i + 1:i + 2] == "(":
            return False
        elif ch == "{" or (ch == "$" and command[i + 1:i + 2] in ("{", "[")):
            expands = True
        elif ch in _CONTROL and ch not in "()$":
            return False
        i += 1
    if quote is not None:
        return False
    return not (quoted_control and (expands or _reinterprets(command)))


def _reinterprets(command: str) -> bool:
    """The command hands quoted text to something that runs it: a `-c`/`-e` style flag (`-lc`),
    `--command`/`--eval`, or a builtin that evaluates subscripts."""
    words = command.split()
    while words and ("=" in words[0].split("[")[0] or words[0] in ("builtin", "command", "time", "!")):
        words = words[1:]
    if words and words[0] in _SUBSCRIPT_BUILTINS:
        return True
    for word in words:
        flag = word.split("=", 1)[0]
        if flag in ("--command", "--eval") or (flag.startswith("-") and not flag.startswith("--")
                                                and flag[-1:] in ("c", "e")):
            return True
    return False

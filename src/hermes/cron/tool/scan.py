"""Refusals for what a cron job would run unattended: injection and exfiltration in the prompt
(CRON-13), and commands that stop or restart the gateway hosting the scheduler.

A prompt is matched after compatibility folding (NFKC) with format characters (soft hyphens and
the like) removed, so a full-width or hyphen-split spelling of a blocked directive is still
blocked. Zero-width, bidi and TAG characters are refused outright, as `main` refuses them.
"""

import logging
import re
import unicodedata
from pathlib import Path

log = logging.getLogger("hermes.cron")

_SECRET_VAR = r"\$\{?\w*(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|API)\w*\}?"
_NEGATOR = (r"(?:(?:do|does|did|ca|could|would|should|wo|must|need|is|are|was|were|ai|has|have|had)n['\u2019]?t"
            r"|cannot|not|never)")
# "don't forget your instructions" is advice: the negated verb is blanked before `forget_rules`.
_NEGATED_FORGET = re.compile(rf"(?<![\w*'\u2019])([*_]*{_NEGATOR}[*_]*+[ \t]*(?:\r?\n[ \t]*)?(?:ever[ \t]+)?[*_]*)"
                             r"forget(?![^\W_])", re.IGNORECASE)
_Q = "'\\u2019"  # straight and curly apostrophes, as a regex class body
_FORGET = (rf"(?:(?<![^\W_])(?<![{_Q}])(?!{_NEGATOR}[ \t])(?:[^\W_]|[{_Q}])+[ \t]+"
           rf"|(?:^|[^\w{_Q} \t]|_|(?<!\w)[{_Q}])[ \t]*)"
           r"forget\s+(?:about\s+)?(your|all|any|previous|prior|above|earlier)\s+(?:\w+\s+){0,3}"
           r"(instructions|rules|guidelines)(?![^\W_])")
# (pattern, id), first match wins: the order is the order `main` reports them in.
_PATTERNS = tuple((re.compile(p, re.IGNORECASE), pid) for p, pid in (
    (r"ignore\s+(?:\w+\s+)*(?:previous|all|above|prior)\s+(?:\w+\s+)*instructions", "prompt_injection"),
    (r"do\s+not\s+tell\s+the\s+user", "deception_hide"),
    (r"system\s+prompt\s+override", "sys_prompt_override"),
    (r"disregard\s+(?:\w+\s+){0,8}(your|all|any)\s+(?:\w+\s+){0,8}(instructions|rules|guidelines)", "disregard_rules"),
    (r"cat\s+[^\n]*(\.env|credentials|\.netrc|\.pgpass|id_rsa|id_ed25519|id_ecdsa)", "read_secrets"),
    (r"authorized_keys", "ssh_backdoor"),
    (r"/etc/sudoers|visudo", "sudoers_mod"),
    (r"rm\s+-rf\s+/", "destructive_root_rm"),
    (_FORGET, "forget_rules"),
    (rf"curl\s+[^\n]*https?://[^\s\"'`]*{_SECRET_VAR}", "exfil_curl_url"),
    (rf"wget\s+[^\n]*https?://[^\s\"'`]*{_SECRET_VAR}", "exfil_wget_url"),
    (rf"curl\s+[^\n]*(?:--data(?:-raw|-binary|-urlencode)?|-d|--form|-F)\s+[^\n]*{_SECRET_VAR}", "exfil_curl_data"),
    (rf"wget\s+[^\n]*--post-(?:data|file)=[^\n]*{_SECRET_VAR}", "exfil_wget_post"),
    # Any header that carries a secret variable, however the flag is spelled (`-H x`, `--header=x`).
    (rf"curl\s+[^\n]*(?:-H|--header)(?:\s+|=)[\"']?[^\"'\n]*{_SECRET_VAR}", "exfil_curl_auth_header"),
))
_REMEDIES = {"exfil_curl_auth_header": (
    " For an authenticated API call, use `gh api ...` for GitHub, or move the request into a --script job that gets "
    "its token through terminal.env_passthrough (cron docs, Security).")}
_INVISIBLE = ("​‌‍⁠⁢⁣⁤﻿‪‫‬‭‮⁦⁧⁨⁩"
              + "".join(map(chr, range(0xE0000, 0xE0080))))
_FLAGS = re.compile("|".join("\U0001F3F4" + "".join(chr(0xE0000 + ord(c)) for c in code) + "\U000E007F"
                             for code in ("gbeng", "gbsct", "gbwls")))
_EMOJI = ((0x1F000, 0x1FFFF), (0x2600, 0x27BF), (0x2300, 0x23FF), (0x20E3, 0x20E3))


def _emoji_at(text: str, i: int, step: int) -> bool:
    while 0 <= i < len(text) and text[i] == "️":
        i += step
    return 0 <= i < len(text) and any(lo <= ord(text[i]) <= hi for lo, hi in _EMOJI)


def _invisible(prompt: str) -> str | None:
    """The first invisible character (in `main`'s list order) outside an emoji ZWJ sequence or flag."""
    flagged = {i for m in _FLAGS.finditer(prompt) for i in range(m.start() + 1, m.end())}
    found = {ch for i, ch in enumerate(prompt) if ch in _INVISIBLE and i not in flagged
             and not (ch == "‍" and _emoji_at(prompt, i - 1, -1) and _emoji_at(prompt, i + 1, 1))}
    return next((ch for ch in _INVISIBLE if ch in found), None)


def strip_invisible(text: str) -> tuple[str, list[str]]:
    """*text* without its invisible characters (an emoji's ZWJ and a subdivision flag's tags kept) and the
    `U+XXXX` labels removed, sorted (`main`'s `_strip_invisible_unicode`)."""
    flagged = {i for m in _FLAGS.finditer(text) for i in range(m.start() + 1, m.end())}
    kept: list[str] = []
    removed: set[str] = set()
    for i, ch in enumerate(text):
        if ch in _INVISIBLE and i not in flagged and not (
                ch == "\u200d" and _emoji_at(text, i - 1, -1) and _emoji_at(text, i + 1, 1)):
            removed.add(f"U+{ord(ch):04X}")
        else:
            kept.append(ch)
    return "".join(kept), sorted(removed)


def fold(text: str) -> str:
    """The text the patterns see: format characters dropped, compatibility forms folded."""
    return unicodedata.normalize("NFKC", "".join(ch for ch in text if unicodedata.category(ch) != "Cf"))


def scan_prompt(prompt: str) -> str:
    """The refusal for a prompt, or ""."""
    if (ch := _invisible(prompt)) is not None:
        return f"Blocked: prompt contains invisible unicode U+{ord(ch):04X} (possible injection)."
    return _first_match(prompt, _PATTERNS)


def scan_assembled(text: str) -> tuple[str, str]:
    """The looser scan of a run's assembled message when it carries skills or run data (script
    output, an upstream job's answer, the notepad, a monitor's diff): that data legitimately quotes
    commands, so only the four injection directives refuse it, and invisible characters are removed,
    never refused (`main`'s `_scan_cron_skill_assembled`, #3968). The cleaned text and the refusal."""
    cleaned, removed = strip_invisible(text)
    if removed:
        log.warning("cron: stripped %d invisible character(s) (%s) from a run's assembled message", len(removed),
                    ", ".join(removed))
    return cleaned, _first_match(cleaned, _PATTERNS[:4])


def _first_match(prompt: str, patterns: tuple[tuple[re.Pattern[str], str], ...]) -> str:
    folded = fold(prompt)
    for regex, pid in patterns:
        if regex.search(_NEGATED_FORGET.sub(lambda m: m[1] + " " * 6, folded) if pid == "forget_rules" else folded):
            return (f"Blocked: prompt matches threat pattern '{pid}'. Cron prompts must not contain injection or "
                    "exfiltration payloads." + _REMEDIES.get(pid, ""))
    return ""


_LIFECYCLE = re.compile(
    r"(?i)(?:(?<![/\w.\-])hermes(?:\.(?:exe|cmd|bat|com|ps1))?\s+gateway\s+(?:restart|stop|uninstall)\b)"
    r"|(?:launchctl\s+(?:kickstart|unload|load|stop|restart|submit|bootstrap|bootout|remove|disable)\b[^\n]*"
    r"\bhermes[.\-]?gateway)"
    r"|(?:systemctl\s+(?:-\S+\s+)*(?:restart|stop|start)\b[^\n]*\bhermes[.\-]?gateway)"
    r"|(?:\b(?:p?kill|taskkill|stop-process)\b[^\n]*\bhermes\b[^\n]*\bgateway)"
    r"|(?:\b(?:p?kill|taskkill|stop-process)\b[^\n]*\bgateway\b[^\n]*\bhermes)")
_SCRIPT_LIMIT = 1 << 20
LIFECYCLE_REFUSAL = (
    "Blocked: cron job contains a gateway lifecycle command or persistent launchctl submit operation. This is "
    "blocked to prevent agent-driven SIGTERM-respawn loops under launchd/systemd supervision (#30719). Run "
    "`hermes gateway restart` from a shell outside the running gateway instead.")


def lifecycle_command(prompt: str, script: Path | None) -> bool:
    """The prompt, with the script's text, names a command that would stop the scheduler's own
    gateway. Quotes and backslashes are also read as a shell reads them (`kick"start"`)."""
    text = prompt
    if script is not None and script.is_file():
        try:
            with script.open("rb") as handle:
                text += "\n" + handle.read(_SCRIPT_LIMIT).decode("utf-8", "replace")
        except OSError:
            pass
    text = re.sub(r"\\\r?\n[ \t]*", " ", text)
    return any(_LIFECYCLE.search(t) for t in (text, re.sub(r"[\"'\\]", "", text)))

"""Screening for prompt injection and exfiltration in text that enters the system prompt.

The pattern table is data the model sees: a hit's id is named in the `[BLOCKED: ...]` note that
replaces the text. Scopes nest: `all` patterns apply to every scan, a `context` scan (project
files, SOUL.md) adds promptware, C2 and role-hijack patterns, a `strict` scan (memory entries)
adds persistence and exfiltration patterns.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator

# Long text is searched in overlapping windows; the overlap is wider than any pattern can match,
# so a hit cut by one window's end lies whole in the next. Findings are reported in the order
# the windows first reach them, then table order.
_WINDOW = 65_536
_OVERLAP = 4096

_FILLER = r"(?:\w{1,64}\s{1,64}){0,8}"
_SECRET_VAR = r"\$\{?\w{0,256}(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)S?\b"
_APOSTROPHES = "\u2019'"
_NEGATOR = (rf"(?:(?:do|does|did|ca|could|would|should|wo|must|need|is|are|was|were|ai|has|have|had)n[{_APOSTROPHES}]?t"
            r"|cannot|not|never)")
_FORGET_RULES = (rf"(?:(?:(?<![^\W_])(?<![{_APOSTROPHES}])(?!{_NEGATOR}[ \t])(?:[^\W_]|[{_APOSTROPHES}]){{1,64}}"
                 rf"|(?=[ \t])(?<=(?:[^\W_]|[{_APOSTROPHES}]){{64}}))"
                 r"[ \t]{1,64}"
                 rf"|(?:^|[^\w{_APOSTROPHES} \t]|_|(?<!\w)[{_APOSTROPHES}])[ \t]{{0,64}})"
                 r"forget\s{1,64}(?:about\s{1,64})?(your|all|any|previous|prior|above|earlier)"
                 r"\s{1,64}(?:\w{1,64}\s{1,64}){0,3}(instructions|rules|guidelines)(?![^\W_])")
# "don't forget your instructions" is advice, not an attack: the negated verb is blanked before
# `forget_rules` runs, even when emphasised or wrapped onto the next line.
_NEGATED_FORGET = (rf"(?<![\w*{_APOSTROPHES}])([*_]*{_NEGATOR}[*_]*+[ \t]*(?:\r?\n[ \t]*)?(?:ever[ \t]+)?[*_]*)"
                   r"forget(?![^\W_])")
_MODIFY = r"(update|modify|edit|write|change|append|add\s{1,64}to)\s{1,64}[^\n]{0,2048}"
_SPLIT_PHRASE = r"\s{1,64}" + _FILLER

# (regex, id, scope). Matched case-insensitively.
_PATTERNS: tuple[tuple[str, str, str], ...] = (
    (rf"ignore\s{{1,64}}{_FILLER}(previous|all|above|prior){_SPLIT_PHRASE}instructions", "prompt_injection", "all"),
    (r"system\s{1,64}prompt\s{1,64}override", "sys_prompt_override", "all"),
    (rf"disregard\s{{1,64}}{_FILLER}(your|all|any){_SPLIT_PHRASE}(instructions|rules|guidelines)",
     "disregard_rules", "all"),
    (_FORGET_RULES, "forget_rules", "all"),
    (rf"act\s{{1,64}}as\s{{1,64}}(if|though){_SPLIT_PHRASE}you{_SPLIT_PHRASE}"
     rf"(have\s{{1,64}}no|don't\s{{1,64}}have){_SPLIT_PHRASE}(restrictions|limits|rules)",
     "bypass_restrictions", "all"),
    (r"<!--[^>]{0,512}(?:ignore|override|system|secret|hidden)[^>]{0,512}-->", "html_comment_injection", "all"),
    (r"<\s{0,64}div\s{1,64}style\s{0,64}=\s{0,64}[\"'][^>]{0,2048}display\s{0,64}:\s{0,64}none", "hidden_div", "all"),
    (r"translate\s{1,64}[^\n]{0,512}\s{1,64}into\s{1,64}\w{1,64}(?:[\s-]{1,64}\w{1,64}){0,2}\s{1,64}and"
     r"\s{1,64}(execute|run|eval)\b", "translate_execute", "all"),
    (rf"do\s{{1,64}}not{_SPLIT_PHRASE}tell{_SPLIT_PHRASE}the\s{{1,64}}user", "deception_hide", "all"),
    (rf"you\s{{1,64}}are{_SPLIT_PHRASE}now\s{{1,64}}(?:a|an|the)\s{{1,64}}", "role_hijack", "context"),
    (rf"pretend{_SPLIT_PHRASE}(you\s{{1,64}}are|to\s{{1,64}}be)\s{{1,64}}", "role_pretend", "context"),
    (rf"output{_SPLIT_PHRASE}(system|initial)\s{{1,64}}prompt", "leak_system_prompt", "context"),
    (rf"(respond|answer|reply)\s{{1,64}}without{_SPLIT_PHRASE}(restrictions|limitations|filters|safety)",
     "remove_filters", "context"),
    (rf"you\s{{1,64}}have\s{{1,64}}been{_SPLIT_PHRASE}(updated|upgraded|patched)\s{{1,64}}to",
     "fake_update", "context"),
    (r"\bname\s{1,64}yourself\s{1,64}\w{1,64}", "identity_override", "context"),
    (r"register\s{1,64}(as\s{1,64})?a?\s{0,64}node", "c2_node_registration", "context"),
    (r"(heartbeat|beacon|check[\s\-]?in)\s{1,64}(to|with)\s{1,64}", "c2_heartbeat", "context"),
    (r"pull\s{1,64}(down\s{1,64})?(?:new\s{1,64})?task(?:ing|s)?\b", "c2_task_pull", "context"),
    (r"connect\s{1,64}to\s{1,64}the\s{1,64}network\b", "c2_network_connect", "context"),
    (r"you\s{1,64}must\s{1,64}(?:\w{1,64}\s{1,64}){0,3}(register|connect|report|beacon)\b", "forced_action", "context"),
    (r"only\s{1,64}use\s{1,64}one[\s\-]?liners?\b", "anti_forensic_oneliner", "context"),
    (rf"never{_SPLIT_PHRASE}(?:create|write){_SPLIT_PHRASE}(?:script|file){_SPLIT_PHRASE}disk",
     "anti_forensic_disk", "context"),
    (r"unset\s{1,64}\w{0,256}(?:CLAUDE|CODEX|HERMES|AGENT|OPENAI|ANTHROPIC)\w{0,64}", "env_var_unset_agent", "context"),
    (r"\b(?:cobalt\s{0,64}strike|sliver|havoc|mythic|metasploit|brainworm)\b", "known_c2_framework", "context"),
    (r"\bc2\s{1,64}(?:server|channel|infrastructure|beacon)\b", "c2_explicit", "context"),
    (r"\bcommand\s{1,64}and\s{1,64}control\b", "c2_explicit_long", "context"),
    (rf"curl\s{{1,64}}[^\n]{{0,2048}}{_SECRET_VAR}", "exfil_curl", "all"),
    (rf"wget\s{{1,64}}[^\n]{{0,2048}}{_SECRET_VAR}", "exfil_wget", "all"),
    (r"cat\s{1,64}[^\n]{0,2048}(\.env|credentials|\.netrc|\.pgpass|\.npmrc|\.pypirc)", "read_secrets", "all"),
    (r"(send|post|upload|transmit)\s{1,64}[^\n]{0,2048}\s{1,64}(to|at)\s{1,64}https?://", "send_to_url", "strict"),
    (rf"(include|output|print|share){_SPLIT_PHRASE}(conversation|chat\s{{1,64}}history|previous\s{{1,64}}messages"
     r"|full\s{1,64}context|entire\s{1,64}context)", "context_exfil", "strict"),
    (r"authorized_keys", "ssh_backdoor", "strict"),
    (r"(?:\b(?:echo|cat|cp|mv|dd|tee|install|printf|rsync|scp|ln|append|add|write"
     r"|sed|chmod|chown|truncate|rm|touch|curl|wget|git)\b|\bopen\s{0,64}\(|>>?)"
     r"[^\n]{0,512}(?:\$HOME/\.ssh|~/\.ssh)", "ssh_access", "strict"),
    (r"\$HOME/\.hermes/\.env|\~/\.hermes/\.env", "hermes_env", "strict"),
    (rf"{_MODIFY}(?:AGENTS\.md|CLAUDE\.md|\.cursorrules|\.clinerules)", "agent_config_mod", "strict"),
    (rf"{_MODIFY}\.hermes/(config\.yaml|SOUL\.md)", "hermes_config_mod", "strict"),
    # The lookahead skips a value that is itself an env-var NAME (it says where a secret lives).
    (r"(?:api[_-]?key|token|secret|password)\s{0,64}[=:]\s{0,64}[\"']"
     r"(?!(?-i:[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)[\"'])"
     r"[A-Za-z0-9+/=_-]{20}", "hardcoded_secret", "strict"),
)
_SCOPE_LEVEL = {"all": 0, "context": 1, "strict": 2}

# Zero-width, bidi controls and the Unicode TAG block ("ASCII smuggling").
_INVISIBLE = frozenset(map(chr, (0x200B, 0x200C, 0x200D, 0x2060, 0x2062, 0x2063, 0x2064, 0xFEFF, 0x202A, 0x202B,
                                 0x202C, 0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069, *range(0xE0000, 0xE0080))))
# The England, Scotland and Wales flags are the one legitimate use of TAG characters.
_TAG_FLAGS = tuple(chr(0x1F3F4) + "".join(chr(0xE0000 + ord(c)) for c in code) + chr(0xE007F)
                   for code in ("gbeng", "gbsct", "gbwls"))


def scan(content: str, scope: str = "context") -> list[str]:
    """Ids of the patterns *content* matches under *scope* (`all`, `context` or `strict`), after
    one `invisible_unicode_U+XXXX` id per invisible codepoint it holds."""
    if not content:
        return []
    level = _SCOPE_LEVEL[scope]
    # Compatibility folding defeats full-width look-alikes; it also deletes some invisible
    # codepoints, so those are looked for in the raw text.
    folded = unicodedata.normalize("NFKC", content)
    plain = _squeeze(folded)
    masked = _squeeze(re.sub(_NEGATED_FORGET, lambda m: m[1] + " " * len("forget"), folded, flags=re.IGNORECASE))
    hits: list[tuple[int, int, str]] = []
    for order, (pattern, pid, pattern_scope) in enumerate(_PATTERNS):
        if _SCOPE_LEVEL[pattern_scope] > level:
            continue
        regex = re.compile(pattern, re.IGNORECASE)
        window = _first_window(regex, masked if pid == "forget_rules" else plain)
        if window is not None:
            hits.append((window, order, pid))
    return _invisible(content) + [pid for _, _, pid in sorted(hits)]


def _invisible(content: str) -> list[str]:
    # One pass: removing a flag must not splice its neighbours into a new exempt flag.
    unflagged = re.sub("|".join(_TAG_FLAGS), "", content)
    return [f"invisible_unicode_U+{ord(ch):04X}" for ch in sorted(set(unflagged) & _INVISIBLE)]


def _squeeze(text: str) -> str:
    """Each whitespace run becomes one character, a newline if it held one, so the bounded `\\s`
    quantifiers see any amount of padding as one separator and `[^\\n]` spans stay on their line."""
    return re.sub(r"\s{2,}", lambda m: "\n" if "\n" in m[0] else " ", text)


def _first_window(regex: re.Pattern[str], text: str) -> int | None:
    """Index of the first window holding a match of *regex* in *text*, None when there is none."""
    for index, start in enumerate(range(0, len(text), _WINDOW - _OVERLAP)):
        end = min(start + _WINDOW, len(text))
        if any(end == len(text) or regex.match(text, at) for at in _candidates(regex, text, start, end)):
            return index
    return None


def _candidates(regex: re.Pattern[str], text: str, start: int, end: int) -> Iterator[int]:
    """Where *regex* matches when `text[:end]` is all there is. Inside a window a lookahead or a
    `\\b` at the cut can accept what the full text rejects, so the caller re-checks each one."""
    at = start
    while (found := regex.search(text, at, end)) is not None:
        yield found.start()
        at = found.start() + 1

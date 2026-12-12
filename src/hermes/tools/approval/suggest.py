"""Propose only routine command shapes reviewed for permanent grants.

Replies echoing a note, smart approval, an earlier grant or a command that merely ran never
count as a person's consent. A suggestion must also cover the original input using the actual
runtime matcher, including its refusal to match compound commands.
"""

import re
from collections import Counter
from collections.abc import Iterable
from typing import NamedTuple

from hermes.core.redact import Mode, Redactor
from hermes.store.approval_history import TerminalReceipt
from hermes.tools.approval import detect
from hermes.tools.approval.decide import allowlist_entry
from hermes.tools.approval.policy import Policy

CLASS = "docker restart/stop/kill (container lifecycle)"
_DOCKER = re.compile(r"(?:(?:/usr/bin|/bin|/usr/sbin|/sbin|/snap/bin)/)?docker (?:restart|stop|kill) ")
_APPROVED = re.compile(r"Command required approval \(.*\) and was approved by the user(?:, then interrupted)?\.",
                       re.DOTALL)


class Proposal(NamedTuple):
    pattern: str
    count: int
    examples: tuple[str, ...]


def _pattern(receipt: TerminalReceipt, policy: Policy) -> str | None:
    if not any(_APPROVED.fullmatch(note) for note in receipt.notes):
        return None
    command = receipt.command
    match = _DOCKER.match(command.strip())
    if not match:
        return None
    pattern = match[0] + "*"
    if pattern in policy.allowlist or not allowlist_entry(command, frozenset({pattern})):
        return None
    scan = detect.scan(command, context=policy.context, protected=policy.protected)
    if not scan.complete or scan.hardline or not scan.primary or scan.primary.key != CLASS:
        return None
    return pattern


def proposals(history: Iterable[TerminalReceipt], policy: Policy, *, min_count: int, limit: int) -> list[Proposal]:
    counts: Counter[str] = Counter()
    examples: dict[str, list[str]] = {}
    redact = Redactor()
    for receipt in history:
        pattern = _pattern(receipt, policy)
        if not pattern:
            continue
        counts[pattern] += 1
        shown = examples.setdefault(pattern, [])
        if len(shown) < 3:
            safe = redact.redact(" ".join(receipt.command.split()), Mode(force=True))
            short = safe[:97] + "..." if len(safe) > 100 else safe
            if short not in shown:
                shown.append(short)
    ranked = sorted((p for p in counts if counts[p] >= max(1, min_count)), key=lambda p: (-counts[p], p))
    return [Proposal(p, counts[p], tuple(examples[p])) for p in ranked[:max(1, limit)]]

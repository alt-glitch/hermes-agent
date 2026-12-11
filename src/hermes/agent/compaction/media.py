"""Pictures through a compaction. A picture rides every later request until something takes it
out, so compaction keeps only the newest: the newest three tool results that carry pictures keep
them (older ones become a placeholder), every picture older than the newest user turn that attached
one is replaced, and a superseded tool picture goes even from the kept tail. A picture is priced at
a flat token cost per route, learned from the provider's own usage (`cache/image_token_costs.json`,
`main`'s file) and never from its encoded size.
"""

import json
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from hermes.agent.compaction.policy import DEFAULT_IMAGE_COST, images, rough_rows, texts
from hermes.agent.compaction.row_kinds import IMAGE_PARTS, Entry, text_of
from hermes.agent.conversation.parts import Earlier, Output, Stub, StubKind, ToolResult, UserMessage
from hermes.core.fs import atomic_write

logger = logging.getLogger(__name__)

KEEP_TOOL_IMAGES = 3
_PLAUSIBLE = (64, 32_768)              # a residual outside this is estimate noise, not a picture's price
_EMA = 0.5


def has_images(content: object) -> bool:
    return isinstance(content, list) and any(isinstance(p, Mapping) and p.get("type") in IMAGE_PARTS for p in content)


def without_images(content: object, placeholder: str) -> list[Any] | None:
    """*content* with each picture a text placeholder; None when it holds none."""
    if not isinstance(content, list) or not has_images(content):
        return None
    return [{"type": "text", "text": placeholder} if isinstance(p, Mapping) and p.get("type") in IMAGE_PARTS else p
            for p in content]


def unpictured(entry: Entry, placeholder: str) -> Entry | None:
    """*entry* with each picture a text placeholder (a tool row's as a stub, a user row's as the words it
    keeps); None when it holds none."""
    parts = without_images(entry.content, placeholder)
    if parts is None:
        return None
    message = entry.message
    if isinstance(message, ToolResult):
        stub = message.body if isinstance(message.body, Stub) else None
        return entry.shortened(Stub(StubKind.NO_PICTURES, tuple(parts), stub.archive if stub else None,
                                    stub.skills if stub else (), stub.failed if stub else False))
    if isinstance(message, UserMessage):
        text = text_of({"content": parts})
        typed = message.user_typed
        message = UserMessage((Earlier(text, text, message.kind, typed, text),))
    return entry.with_row({**entry.row, "content": parts}, message)


def retire_tool_images(rows: list[Entry], spared: range = range(0)) -> None:
    """Older tool results give up their pictures; the newest three (and the unread round) keep them."""
    seen = 0
    for i in range(len(rows) - 1, -1, -1):
        if rows[i].role != "tool" or not has_images(rows[i].content):
            continue
        seen += 1
        if seen > KEEP_TOOL_IMAGES and i not in spared and (kept := unpictured(rows[i], texts()["media"]["tool"])):
            rows[i] = kept


def strip_history(rows: Sequence[Entry], spared: range = range(0)) -> list[Entry]:
    """Pictures before the newest user turn that attached one are replaced; the opening attachment
    goes once a newer tool picture exists; of the tool pictures only the newest stays."""
    def newest(role: str) -> int:
        return max((i for i, e in enumerate(rows) if e.role == role and has_images(e.content)), default=-1)

    anchor, tool_anchor = newest("user"), newest("tool")
    media = texts()["media"]
    out = list(rows)
    for i, entry in enumerate(rows):
        stale = i not in spared and ((anchor > 0 and i < anchor) or (anchor == 0 and i == 0 and tool_anchor > 0)
                                     or (entry.role == "tool" and i != tool_anchor))
        if stale and (kept := unpictured(entry, media["user"])) is not None:
            out[i] = kept
    return out


def _key(model: str, base_url: str) -> str:
    url = base_url if "://" in base_url else f"http://{base_url}"
    try:
        host = (urlsplit(url).hostname or "") if base_url else ""
    except ValueError:
        host = ""
    return f"{model or ''}@{host}"


def _table(home: Path) -> dict[str, int]:
    try:
        raw = json.loads((home / "cache" / "image_token_costs.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    lo, hi = _PLAUSIBLE
    return {k: v for k, v in raw.items() if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi} \
        if isinstance(raw, dict) else {}


def image_cost(home: Path, model: str, base_url: str) -> int:
    """The learned price of one picture on this route, else the flat default."""
    return _table(home).get(_key(model, base_url), DEFAULT_IMAGE_COST)


def learn(home: Path, model: str, base_url: str, *, anchor: int, anchor_rows: int,
          request: Sequence[Mapping[str, Any]], prompt: int) -> int | None:
    """The price the provider just charged per new picture: its prompt count, less the last reading
    and the text the request added since. Blended into the stored price and saved; None when this
    reply teaches nothing (no reading to compare with, no new picture, an implausible residual)."""
    delta = request[anchor_rows:]
    count = sum(map(images, delta))
    if prompt <= 0 or anchor <= 0 or count <= 0:
        return None
    observed = (prompt - anchor - rough_rows(delta, 0)) // count
    if not _PLAUSIBLE[0] <= observed <= _PLAUSIBLE[1]:
        return None
    table, key = _table(home), _key(model, base_url)
    prior = table.get(key)
    table[key] = observed if prior is None else int(prior + _EMA * (observed - prior))
    try:
        (home / "cache").mkdir(parents=True, exist_ok=True)
        atomic_write(home / "cache" / "image_token_costs.json",
                     json.dumps(table, indent=0, separators=(",", ":"), ensure_ascii=False).encode())
    except OSError:
        logger.debug("could not save the learned picture price", exc_info=True)
    return table[key]

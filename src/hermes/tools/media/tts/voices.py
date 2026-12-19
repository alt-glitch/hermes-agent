"""ElevenLabs voice search behind `text_to_speech(find_voices=...)`: the public Voice Library
(`GET /v1/shared-voices`, the default) or the account's own voices (`GET /v2/voices`), one compact page
at a time. `next_page` is opaque to the model: a page number or a cursor token."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from hermes.model import Cancel
from hermes.tools.net import Http, HttpError

SOURCES = ("library", "account")
LIBRARY_SORTS = ("usage_character_count_1y", "trending", "cloned_by_count", "created_date")
_FILTERS = ("gender", "age", "accent", "language")


def tool_error(message: str) -> str:
    return json.dumps({"error": message, "success": False}, ensure_ascii=False)


def _clip(text: Any, limit: int = 240) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _row(voice: Mapping[str, Any]) -> dict[str, Any]:
    """A library row carries its traits at the top level, an account row under `labels`."""
    labels = voice.get("labels") if isinstance(voice.get("labels"), dict) else {}
    assert isinstance(labels, dict)
    row: dict[str, Any] = {"voice_id": voice.get("voice_id"), "name": voice.get("name")}
    for key in ("gender", "age", "accent", "language", "descriptive", "use_case"):
        if value := voice.get(key) or labels.get(key) or labels.get(key.replace("_", " ")):
            row[key] = value
    if voice.get("category"):
        row["category"] = voice["category"]
    if voice.get("description"):
        row["description"] = _clip(voice["description"])
    if voice.get("rate") not in (None, 1, 1.0):   # a library voice billed at its own credit multiplier
        row["credit_rate"] = voice["rate"]
    if voice.get("preview_url"):
        row["preview_url"] = voice["preview_url"]
    return row


def _query(source: str, find: Mapping[str, Any], page: str, size: int) -> tuple[str, dict[str, Any]]:
    """`(path, params)`; raises ValueError for a bad cursor or sort."""
    def arg(name: str) -> str:
        return str(find.get(name) or "").strip()

    params: dict[str, Any] = {"page_size": size, **{n: arg(n).lower() for n in _FILTERS if arg(n)}}
    if arg("query"):
        params["search"] = arg("query")
    if source == "account":
        params["include_total_count"] = "false"
        if page:
            params["next_page_token"] = page
        return "/v2/voices", params
    sort = arg("sort").lower()
    if page and not page.isdigit():
        raise ValueError(f"Invalid library page {page!r}: pass next_page from the previous result.")
    if sort and sort not in LIBRARY_SORTS:
        raise ValueError(f"find_voices.sort must be one of {', '.join(LIBRARY_SORTS)}")
    params["sort"] = sort or LIBRARY_SORTS[0]
    if use_case := arg("use_case").lower():
        params["use_cases"] = [use_case]
    params["page"] = int(page or 0)
    return "/v1/shared-voices", params


def search(find: Mapping[str, Any], own: Mapping[str, Any], key: str, environ: Mapping[str, str],
           cancel: Cancel) -> str:
    """One page of voices from the source *find* names, as the tool's JSON result."""
    source = (str(find.get("source") or "").strip() or SOURCES[0]).lower()
    if source not in SOURCES:
        return tool_error(f"find_voices.source must be one of {', '.join(SOURCES)}")
    try:
        size = max(1, min(100, int(find.get("page_size") or 20)))
    except (TypeError, ValueError):
        size = 20
    page = str(find.get("page") or "").strip()
    try:
        path, params = _query(source, find, page, size)
    except ValueError as error:
        return tool_error(str(error))
    base = str(own.get("base_url") or "https://api.elevenlabs.io").rstrip("/")
    try:
        response = Http(environ, cancel=cancel, timeout=20.0).get(
            base + path, params=params, headers={"xi-api-key": key, "accept": "application/json"},
            raise_for_status=False)
    except OSError as error:
        return tool_error(f"ElevenLabs voice search failed: {error}")
    except HttpError as error:
        return tool_error(f"ElevenLabs voice search failed: {error}")
    if response.status != 200:
        return tool_error(f"ElevenLabs voice search failed (HTTP {response.status}): {response.text()[:300]}")
    try:
        body = response.json()
    except ValueError:
        return tool_error("ElevenLabs voice search returned a non-JSON body")
    voices = [_row(v) for v in body.get("voices") or [] if isinstance(v, dict)]
    more = None
    if body.get("has_more"):
        more = (body.get("next_page_token") or None) if source == "account" else str(int(page or 0) + 1)
    result: dict[str, Any] = {"success": True, "source": source, "count": len(voices), "voices": voices,
                              "next_page": more, "configured_voice_id": own.get("voice_id") or None}
    if source == "library" and body.get("total_count"):
        result["total"] = body["total_count"]
    return json.dumps(result, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class AccountVoices:
    """(voice_id, "Name (category)") pairs, or why there are none: `unauthorized` for a refused key (a state the
    person fixes, not an outage), `unreachable` for anything else."""
    voices: tuple[tuple[str, str], ...] = ()
    refused: Literal["", "unauthorized", "unreachable"] = ""


def account_voices(base_url: str, key: str, environ: Mapping[str, str]) -> AccountVoices:
    """The account's voices for a settings picker (main's /api/audio/elevenlabs/voices: `GET /v1/voices`), from
    `tts.elevenlabs.base_url` ("" = ElevenLabs). Only voice metadata leaves; the key stays here."""
    base = (base_url.strip() or "https://api.elevenlabs.io").rstrip("/")
    try:
        response = Http(environ, timeout=10.0).get(base + "/v1/voices", raise_for_status=False,
                                                   headers={"xi-api-key": key, "accept": "application/json"})
    except (OSError, HttpError):
        return AccountVoices(refused="unreachable")
    if response.status in (401, 403):
        return AccountVoices(refused="unauthorized")
    try:
        body = response.json() if response.status == 200 else None
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return AccountVoices(refused="unreachable")
    voices = []
    for voice in body.get("voices") or ():
        if isinstance(voice, dict) and (voice_id := str(voice.get("voice_id") or "").strip()):
            name = str(voice.get("name") or voice_id).strip() or "Voice"
            category = str(voice.get("category") or "").strip()
            voices.append((voice_id, f"{name} ({category})" if category else name))
    return AccountVoices(voices=tuple(voices))

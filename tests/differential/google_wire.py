"""Run one side's Google AI Ultra wire code over a corpus and print what it made, for
test_plugins_google_wire_vs_main.py. Usage: `python google_wire.py <plugin dir> < corpus.json`.

The plugin directory is imported as a package of its own (no `__init__`: main's registers providers with its core),
so the same script runs main's plugin under `main`'s interpreter (b.sh) and the port under this tree's. Each case
names a function of main's modules that the port carries: the error policy, the tool-schema translation, the
Interactions request builder, the stream translation and the HTTP error wording."""

import importlib
import json
import re
import sys
import types
from typing import Any

_ID = re.compile(r"\b(chatcmpl|call)-?_?[0-9a-f]{12}\b")


def _package(path: str) -> dict[str, Any]:
    package = types.ModuleType("google_side")
    package.__path__ = [path]
    sys.modules["google_side"] = package
    return {name: importlib.import_module(f"google_side.{name}")
            for name in ("error_policy", "schema", "interactions", "dpop")}


def _plain(value: Any) -> Any:
    if isinstance(value, types.SimpleNamespace):
        return {k: _plain(v) for k, v in vars(value).items() if k not in ("id", "created")}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, str):
        return _ID.sub(r"\1-ID", value)
    return value


class _Response:
    def __init__(self, status: int, headers: dict[str, str], text: str) -> None:
        self.status_code, self.headers, self.text = status, headers, text

    def json(self) -> Any:
        return json.loads(self.text)


def run(case: dict[str, Any], mods: dict[str, Any]) -> Any:
    kind = case["kind"]
    if kind == "classify":
        decision = mods["error_policy"].classify_google_error(case["status"], case["body"], case["retry_after"],
                                                              model=case["model"])
        return _plain(vars(decision))
    if kind == "schema":
        schema = mods["schema"]
        return {"prepared": schema.prepare_gemini_tool_parameters(case["schema"]),
                "sanitized": schema.sanitize_gemini_tool_parameters(case["schema"])}
    if kind == "request":
        return mods["interactions"].build_interactions_request(**case["args"])
    if kind == "stream":
        wire = mods["interactions"]
        state = wire.StreamState()
        chunks = []
        for event in case["events"]:
            chunks.extend(wire.translate_stream_event(event, case["model"], state))
        return _plain({"chunks": chunks, "status": state.status, "done": state.hop_done})
    if kind == "http_error":
        error = mods["interactions"].http_error(_Response(case["status"], case["headers"], case["text"]),
                                                body_text=case["text"], api_key="k", base_url=case["base_url"],
                                                key_guidance=False, per_user_quota=True, model=case["model"])
        return _plain({"message": str(error), "code": error.code, "status": error.status_code,
                       "retry_after": error.retry_after, "details": error.details})
    if kind == "id_token":
        return mods["dpop"].validate_id_token_claims(case["token"], expected_client_id=case["client"],
                                                     expected_nonce=case["nonce"], now=case["now"])
    if kind == "scopes":
        return mods["dpop"].validate_granted_scopes(case["scope"])
    if kind == "date_offset":
        return mods["dpop"].parse_server_date_offset(case["date"], now=case["now"])
    if kind == "countdown":
        return mods["error_policy"].format_countdown(case["seconds"])
    raise ValueError(kind)


def main() -> None:
    mods = _package(sys.argv[1])
    out = []
    for case in json.load(sys.stdin):
        try:
            out.append({"ok": run(case, mods)})
        except Exception as error:  # the error itself is the compared result
            out.append({"error": type(error).__name__, "message": _ID.sub(r"\1-ID", str(error)),
                        "code": getattr(error, "code", None), "relogin": getattr(error, "relogin_required", None)})
    json.dump(out, sys.stdout, default=str, sort_keys=True)


if __name__ == "__main__":
    main()

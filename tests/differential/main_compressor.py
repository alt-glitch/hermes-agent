"""Run `main`'s `ContextCompressor.compress` in-process on given rows, for behaviors no scripted
conversation reaches cheaply. Run with `main`'s interpreter under `b.sh`:
`python main_compressor.py <spec.json>`. The spec names the checkout, the home (archives go under it),
the window (and `compression.threshold_tokens`, optional), the session id, today's date, the
summarizer's reply, and the cases, each
`{"rows": [...], "focus": str | null, "previous": str | null, "fail": str | null}` (*fail*: the
summarizer raises this error, so the deterministic fallback summary is used). Prints one JSON line: per case, the
summarizer's request (`null` when none was made) and the rows `compress` returned (each without
`main`'s private bookkeeping keys).
"""
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch


def main() -> None:
    spec = json.loads(Path(sys.argv[1]).read_text())
    os.environ["HERMES_HOME"] = spec["home"]
    sys.path.insert(0, spec["checkout"])
    import agent.context_compressor as cc

    out = []
    for case in spec["cases"]:
        compressor = cc.ContextCompressor(model="fake-model", quiet_mode=True, provider="custom",
                                          base_url="http://127.0.0.1:9/v1", api_key="sk-fake",
                                          config_context_length=spec["context_length"],
                                          threshold_tokens_cap=spec.get("threshold_tokens"))
        compressor._session_id = spec["session_id"]
        if case.get("previous"):
            compressor._previous_summary = case["previous"]
        sent, fail = [], case.get("fail")

        def summarize(_self, messages, *_args, _sent=sent, _fail=fail, **_kwargs):
            _sent.append([dict(m) for m in messages])
            if _fail:
                raise RuntimeError(_fail)
            return spec["summary"]

        with patch.object(cc.ContextCompressor, "_call_summary_llm", summarize), \
                patch.object(cc, "_today_for_prompt", lambda: spec["today"]):
            rows = compressor.compress([dict(r) for r in case["rows"]], current_tokens=10**6,
                                       focus_topic=case.get("focus"))
        kept = ("role", "content", "api_content", "tool_calls", "tool_call_id")
        out.append({"requests": sent, "rows": [{k: r[k] for k in kept if k in r} for r in rows]})
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()

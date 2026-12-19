"""Run `main`'s `ContextCompressor.compress` in-process on given rows, for behaviors no scripted
conversation reaches cheaply. Run with `main`'s interpreter under `b.sh`:
`python main_compressor.py <spec.json>`. The spec names the checkout, the home (archives go under it),
the window (and `compression.threshold_tokens`, optional), the session id, today's date, the
summarizer's reply, and the cases, each
`{"rows": [...], "focus": str | null, "previous": str | null, "fail": str | null, "keep": int | null}` (*fail*: the
summarizer raises this error, so the deterministic fallback summary is used; *keep*: `/compress here N`, the last N
exchanges split off before and rejoined after, as `compress_now` does). Prints one JSON line: per case, the
summarizer's request (`null` when none was made) and the rows `compress` returned (each without
`main`'s private bookkeeping keys).
"""
import json
import os
import sys
import time
from itertools import count
from pathlib import Path
from unittest.mock import Mock, patch


def archive_clock(step: int) -> Mock:
    """Only the archive writer's UTC filename clock. Advance per read for rollover tests."""
    seconds = count(1_788_000_000, step)
    clock = Mock(wraps=time)
    clock.gmtime.side_effect = lambda: time.gmtime(next(seconds))
    return clock


def main() -> None:
    spec = json.loads(Path(sys.argv[1]).read_text())
    os.environ["HERMES_HOME"] = spec["home"]
    sys.path.insert(0, spec["checkout"])
    import agent.context_compressor as cc
    import tools.results as results
    from hermes_cli.partial_compress import rejoin_compressed_head_and_tail, split_history_for_partial_compress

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
                patch.object(cc, "_today_for_prompt", lambda: spec["today"]), \
                patch.object(results, "time", archive_clock(spec["archive_step"])):
            given, tail = [dict(r) for r in case["rows"]], []
            if case.get("keep") is not None:  # `/compress here [N]` (compress_now's split and rejoin)
                head, tail = split_history_for_partial_compress(given, case["keep"])
                given = head if tail else given
            rows = compressor.compress(given, current_tokens=10**6, focus_topic=case.get("focus"))
            if tail:
                rows = rejoin_compressed_head_and_tail(rows, tail)
        kept = ("role", "content", "api_content", "tool_calls", "tool_call_id")
        out.append({"requests": sent, "rows": [{k: r[k] for k in kept if k in r} for r in rows]})
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()

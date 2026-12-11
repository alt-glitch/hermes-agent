"""The one gate for pictures in tool results (`hermes.tools.vision.routing.pictures_in_results`) answers as
`main`'s `tools.vision_tools._native_tool_result_images` over a grid of routes and configs. The gate decides
both what a tool returns (`ToolContext.pictures`) and two tool descriptions (browser_exec's vision header,
vision_analyze's availability), which before this round always read False on the surface."""
from __future__ import annotations

import itertools
import json
import os
import subprocess

from tests.differential.main_tree import environment, requires_main

from hermes.tools.vision.routing import pictures_in_results

PROVIDERS = ("anthropic", "openrouter", "openai", "custom", "auto", "", "nous", "deepseek", "gemini", "xai")
MODELS = ("anthropic/claude-sonnet-4.5", "claude-sonnet-4.5", "openai/gpt-5", "gpt-4o", "deepseek/deepseek-chat",
          "google/gemini-2.5-pro", "meta-llama/llama-3.1-8b-instruct", "x-ai/grok-4")
CONFIGS = ({}, {"agent": {"image_input_mode": "text"}}, {"agent": {"image_input_mode": "native"}},
           {"auxiliary": {"vision": {"provider": "openrouter", "model": "google/gemini-2.5-flash"}}},
           {"model": {"supports_vision": False}})
# The model layer's `supports_vision` does not know vendor/model ids on the Nous Portal (main's catalog lookup
# does), so a Nous route reads as text-only here: the model lead's table (told in plans/model.md).
KNOWN = {("nous", "anthropic/claude-sonnet-4.5"), ("nous", "openai/gpt-5")}
GRID = [{"provider": p, "model": m, "config": c} for p, m, c in itertools.product(PROVIDERS, MODELS, CONFIGS)]

_MAIN = """
import json, sys
from tools.vision_tools import _native_tool_result_images
out = []
for row in json.load(sys.stdin):
    try:
        out.append(bool(_native_tool_result_images(row["provider"], row["model"], row["config"])))
    except Exception as exc:
        out.append(repr(exc))
print(json.dumps(out))
"""


@requires_main
def test_the_picture_gate_answers_as_main(tmp_path) -> None:
    env = {**environment(), "HERMES_HOME": str(tmp_path / "home"), "HOME": str(tmp_path),
           "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    (tmp_path / "home").mkdir()
    from tests.differential.main_tree import venv

    done = subprocess.run([str(venv() / "bin" / "python"), "-c", _MAIN], input=json.dumps(GRID), text=True,
                          capture_output=True, env=env, cwd=str(tmp_path), timeout=300, check=True)
    theirs = json.loads(done.stdout.strip().splitlines()[-1])
    ours = [pictures_in_results(r["config"], r["provider"], r["model"], r["provider"]) for r in GRID]
    differ = [(r["provider"], r["model"], r["config"], m, o) for r, m, o in zip(GRID, theirs, ours, strict=True)
              if m != o and (r["provider"], r["model"]) not in KNOWN]
    assert not differ, f"{len(differ)} of {len(GRID)} differ: {differ[:12]}"

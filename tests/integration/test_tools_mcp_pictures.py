"""An MCP tool's image handed to a model that sees pictures in a tool result, through a real profile home,
the real stand-in server (`mcp_servers/server.py`, a stdio child) and the real dispatch.

Where the conversation's route takes pictures (`ToolContext.pictures`) the result keeps its JSON text
(with the `MEDIA:` path) and carries the picture in `ToolOutcome.parts`; elsewhere it is the text alone.
How the parts reach the model per route is `test_agent_tool_images.py`'s; what `main` sends,
`tests/differential/test_agent_tool_images_vs_main.py`'s.
"""
from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_agent_tool_images import Pillow
from tests.integration.test_tools_mcp import Profile, stdio_entry

pytestmark = pytest.mark.platforms("linux")

HEADER = "The image(s) from this call are attached — inspect them with your native vision."


@pytest.fixture
def profile(tmp_path: Path) -> Iterator[Any]:
    made: list[Profile] = []

    def make(servers: str) -> Profile:
        made.append(Profile(tmp_path / f"p{len(made)}", servers))
        return made[-1]

    yield make
    for p in made:
        p.hub.close()


def test_a_route_that_sees_gets_the_picture_beside_the_text(profile: Any) -> None:
    p: Profile = profile(stdio_entry("test", "tools,photo"))
    outcome = p.call(p.surface(), "mcp__test__photo", {}, p.ctx(pictures=True, packages=Pillow()))
    saved = re.fullmatch(r"a photo\nMEDIA:(\S+)", json.loads(outcome.content)["result"])
    assert saved is not None and Path(saved[1]).parent == p.path / "cache" / "images"
    url = "data:image/png;base64," + base64.b64encode(Path(saved[1]).read_bytes()).decode()
    assert outcome.parts == ({"type": "text", "text": outcome.content}, {"type": "text", "text": HEADER},
                             {"type": "image_url", "image_url": {"url": url}})


def test_elsewhere_and_for_pixels_that_do_not_decode_the_result_is_the_text(profile: Any) -> None:
    """No pictures on the route; no Pillow to check the pixels; the stand-in's `image`, whose PNG is cut
    short (one undecodable picture makes a provider refuse the whole request)."""
    p: Profile = profile(stdio_entry("test", "tools,photo"))
    cases = (("photo", p.ctx(packages=Pillow())), ("photo", p.ctx(pictures=True)),
             ("image", p.ctx(pictures=True, packages=Pillow())))
    for tool, ctx in cases:
        outcome = p.call(p.surface(), f"mcp__test__{tool}", {}, ctx)
        assert outcome.parts == () and "\nMEDIA:" in json.loads(outcome.content)["result"]


def test_a_capped_image_stays_a_path_with_a_note(profile: Any) -> None:
    p: Profile = profile(stdio_entry("test", "tools,photo"))
    (p.path / "config.yaml").write_text((p.path / "config.yaml").read_text() + "vision:\n  max_calls_per_image: 1\n")
    ctx = p.ctx(pictures=True, packages=Pillow())
    first = p.call(p.surface(), "mcp__test__photo", {}, ctx)
    second = p.call(p.surface(), "mcp__test__photo", {}, ctx)
    assert len(first.parts) == 3 and second.parts == ()
    assert json.loads(second.content)["result"].endswith(
        ": not attached; this image is already in context (vision.max_calls_per_image).")

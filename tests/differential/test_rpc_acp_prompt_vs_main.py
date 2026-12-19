"""An editor's ACP prompt becomes the same user message as in `main`: the text blocks, and each attached file inlined
under the header the model has always seen (`[Attached file: NAME]`, `URI: ...`), capped at 512 KiB, with the same
notes for a binary, a truncated, an unreadable, or a non-file resource.

`main`: `acp_adapter.content._content_blocks_to_openai_user_content` (text-only prompts come back as one string).
Here: `hermes.rpc.acp.prompts.prompt_text`. Prompts are generated (seeded, 600) from text blocks (empty, unicode),
`resource_link`s to real files on disk (UTF-8, UTF-8 with BOM, Latin-1, NUL bytes under a text and a binary mime,
larger than the cap, missing, a directory) spelled as `file://` URIs, `file://localhost`, bare paths, percent-encoded
names, another host, `https:` and `zed:` schemes, with and without name and title; and embedded resources (text,
base64 blobs valid and not, binary, over the cap). Images, image files and audio are left out: main inlines them,
the rewrite refuses images until `turn.send` carries them (its `initialize` does not advertise them).
"""

import base64
import json
import random
from pathlib import Path
from typing import Any
from urllib.parse import quote

from acp.schema import (
    EmbeddedResourceContentBlock,
    ResourceContentBlock,
    TextContentBlock,
)
from pydantic import TypeAdapter
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.rpc.acp.prompts import MAX_RESOURCE_BYTES, prompt_text

MAIN = (
    "import json, sys\n"
    "from pydantic import TypeAdapter\n"
    "from acp.schema import EmbeddedResourceContentBlock, ResourceContentBlock, TextContentBlock\n"
    "from acp_adapter.content import _content_blocks_to_openai_user_content\n"
    "adapter = TypeAdapter(list[TextContentBlock | ResourceContentBlock | EmbeddedResourceContentBlock])\n"
    "print(json.dumps([_content_blocks_to_openai_user_content(adapter.validate_python(p))\n"
    "                  for p in json.load(sys.stdin)]))\n"
)
BLOCKS = TypeAdapter(list[TextContentBlock | ResourceContentBlock | EmbeddedResourceContentBlock])
TEXTS = ["", "look at this", "é ü — ok", "line one\nline two", "/review"]
MIMES = [None, "text/plain", "application/json", "application/octet-stream", "text/markdown; charset=utf-8"]


def files(root: Path) -> dict[str, Path]:
    made = {
        "notes.txt": b"plain words\n",
        "bom.md": "﻿# Title\n".encode(),
        "latin.txt": "caf\xe9".encode("latin-1"),
        "nul.txt": b"a\x00b",
        "blob.bin": bytes(range(256)),
        "big.log": b"x" * (MAX_RESOURCE_BYTES + 100),
        "with space é.txt": b"spaced",
    }
    out = {}
    for name, data in made.items():
        (root / name).write_bytes(data)
        out[name] = root / name
    (root / "folder").mkdir()
    out["folder"] = root / "folder"
    out["missing.txt"] = root / "missing.txt"
    return out


def uri(rng: random.Random, path: Path) -> str:
    kind = rng.choice(["file", "localhost", "bare", "quoted", "other-host", "https", "zed"])
    if kind == "file":
        return path.as_uri()
    if kind == "localhost":
        return "file://localhost" + quote(str(path))
    if kind == "bare":
        return str(path)
    if kind == "quoted":
        return "file://" + quote(str(path))
    if kind == "other-host":
        return "file://box" + quote(str(path))
    return f"{kind}://example/{path.name}"


def block(rng: random.Random, paths: dict[str, Path]) -> dict[str, Any]:
    kind = rng.choice(["text", "link", "link", "embedded-text", "embedded-blob"])
    if kind == "text":
        return {"type": "text", "text": rng.choice(TEXTS)}
    if kind == "link":
        path = paths[rng.choice(sorted(paths))]
        out: dict[str, Any] = {"type": "resource_link", "uri": uri(rng, path), "name": rng.choice(["", path.name, "N"])}
        if rng.random() < 0.4:
            out["title"] = rng.choice(["", "T", path.name])
        if (mime := rng.choice(MIMES)) is not None:
            out["mimeType"] = mime
        return out
    resource: dict[str, Any] = {"uri": rng.choice(["file:///w/a.py", "mem://x", ""])}
    if (mime := rng.choice(MIMES)) is not None:
        resource["mimeType"] = mime
    if kind == "embedded-text":
        resource["text"] = rng.choice(TEXTS)
    else:
        data = rng.choice([b"hello", b"\x00\x01binary", "é".encode(), b"y" * (MAX_RESOURCE_BYTES + 5)])
        resource["blob"] = base64.b64encode(data).decode() if rng.random() < 0.85 else "not base64!"
    return {"type": "resource", "resource": resource}


@requires_baseline
def test_a_prompt_becomes_the_message_main_made(tmp_path: Path) -> None:
    rng = random.Random(1219)
    paths = files(tmp_path)
    prompts = [[block(rng, paths) for _ in range(rng.randint(1, 4))] for _ in range(600)]
    theirs = run_baseline(MAIN, prompts)
    mine = [prompt_text(BLOCKS.validate_python(prompt)) for prompt in prompts]
    differ = [(p, m, t) for p, m, t in zip(prompts, mine, theirs, strict=True) if m != t]
    assert not differ, f"{len(differ)} of {len(prompts)} differ; first: {json.dumps(differ[:2])[:3000]}"

"""A file a person attaches that is not a picture reaches the model as `main` gives it (desktop-v1's 10:00 report).

`main`'s desktop stages a dropped or pasted file under the profile's `attachments/` and sends it as an `@file:`
reference that the turn expands (`agent/context_references.py` `preprocess_context_references`; `attachments/` is
admitted beside the workspace, #110174): a text file is inlined in a fence under `--- Attached Context ---`, a binary
or oversized one is pointed at where the agent's tools find it (the sandbox's path on docker, 76577), past a quarter
of the context window a warning is added, past half the turn is refused. Before, the rewrite gave the model only the
typed words: `_pictures` passed images on and every other file stayed on the user row for clients.

The person's words are held fixed on both sides (they carry the `@file:` tokens here, as `main`'s composer writes
them); what is compared is the whole text the model is sent for them, and the refusal's words. `main` runs its own
function through `b.sh` on a home of its own; ours runs `prompt_context.attached` on files at the same paths."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from tests.differential import oneshot

from hermes.model import Cancel
from hermes.rpc import prompt_context
from hermes.tools.exec.environment import seen_by_agent

pytestmark = pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")

CHECKOUT = Path(os.environ.get("HERMES_MAIN", "/home/dev/workspaces/_refs/hermes-baseline"))
MAIN = """
import json, os, sys
sys.path.insert(0, sys.argv[1])
from agent.context_references import preprocess_context_references
out = []
for case in json.loads(sys.stdin.read()):
    os.environ["TERMINAL_ENV"] = case["backend"]
    done = preprocess_context_references(case["text"], cwd=case["cwd"], allowed_root=case["cwd"],
                                         context_length=case["window"])
    out.append({"message": done.message, "blocked": done.blocked, "warnings": done.warnings})
print(json.dumps(out))
"""

WORDS = "What do these say?"
TEXT = b"Use pnpm, not npm.\nThe build runs in CI only.\n"
CASES: list[tuple[str, list[tuple[str, bytes]], int, str]] = [
    ("text", [("notes.txt", TEXT)], 128_000, "local"),
    ("code fence", [("build.py", b"print('hi')\n"), ("conf.yaml", b"a: 1\n")], 128_000, "local"),
    ("utf-8 bom", [("bom.md", b"\xef\xbb\xbf# Title\n")], 128_000, "local"),
    ("pdf", [("report.pdf", b"%PDF-1.7\n" + bytes(range(256)))], 128_000, "local"),
    ("nul byte", [("blob.dat", b"head\x00tail")], 128_000, "local"),
    ("docker path", [("report.pdf", b"%PDF-1.7\n")], 128_000, "docker"),
    ("ssh path", [("archive.zip", b"PK\x03\x04")], 128_000, "ssh"),
    ("space in name", [("my notes.txt", TEXT)], 128_000, "local"),
    ("not utf-8", [("latin.txt", "café\n".encode("latin-1"))], 128_000, "local"),
    ("oversized by size", [("big.log", b"x" * 9_000)], 4_000, "local"),
    ("oversized by tokens", [("dense.txt", "字".encode() * 1_500)], 2_000, "local"),
    ("soft warning", [("half.txt", b"word " * 800)], 6_000, "local"),
    ("refused", [("a.txt", b"word " * 700), ("b.txt", b"word " * 700)], 4_000, "local"),
    ("seventeen", [(f"f{i}.txt", f"file {i}\n".encode()) for i in range(17)], 128_000, "local"),
]


def _token(path: Path) -> str:
    return prompt_context._reference(str(path))


def test_attached_documents_reach_the_model_as_mains_file_references(tmp_path: Path) -> None:
    home, workspace = tmp_path / "home", tmp_path / "workspace"
    workspace.mkdir(parents=True)
    ours, sent = [], []
    for index, (_label, files, window, backend) in enumerate(CASES):
        paths = []
        for name, data in files:
            path = home / "attachments" / f"u{index}-{len(paths)}" / name
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
            paths.append(path)
        text = " ".join([WORDS, *(_token(p) for p in paths)])
        documents = [prompt_context.Document(p, str(p), seen_by_agent(p, home, backend)) for p in paths]
        try:
            extra = prompt_context.attached(documents, window, Cancel())
            ours.append({"message": f"{text}\n\n{extra}" if extra else text, "blocked": False})
        except prompt_context.TooLarge as refused:
            ours.append({"refused": str(refused), "blocked": True})
        sent.append({"text": text, "cwd": str(workspace), "window": window, "backend": backend})
    script = tmp_path / "main_refs.py"
    script.write_text(MAIN)
    done = subprocess.run(
        [str(oneshot.BSH), str(oneshot.MAIN_BIN.parent / "python"), str(script), str(CHECKOUT)],
        input=json.dumps(sent), env=dict(os.environ, BENCH_HOME=str(home)),
        capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    mains = json.loads(done.stdout.strip().splitlines()[-1])
    for (label, *_), mine, theirs in zip(CASES, ours, mains, strict=True):
        assert mine["blocked"] == theirs["blocked"], label
        if theirs["blocked"]:
            assert mine["refused"] == "\n".join(theirs["warnings"]), label
        else:
            assert mine["message"] == theirs["message"], label


def test_the_agent_finds_a_staged_file_where_mains_tools_do(tmp_path: Path) -> None:
    """The path the model is told for each terminal backend, against `main`'s `to_agent_visible_cache_path`."""
    home = tmp_path / "home"
    inside = home / "attachments" / "u1" / "a b.pdf"
    composer = home / "composer-pastes" / "paste.txt"
    outside = tmp_path / "elsewhere" / "c.pdf"
    for path in (inside, composer, outside):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"%PDF")
    backends = ["local", "docker", "modal", "ssh", "daytona", "vercel_sandbox"]
    cases = [(str(p), b) for p in (inside, composer, outside) for b in backends]
    script = tmp_path / "main_seen.py"
    script.write_text("import json, os, sys\nsys.path.insert(0, sys.argv[1])\n"
                      "from terminal_backends.credential_files import to_agent_visible_cache_path\nout = []\n"
                      "for path, backend in json.loads(sys.stdin.read()):\n"
                      "    os.environ['TERMINAL_ENV'] = backend\n"
                      "    out.append(to_agent_visible_cache_path(path))\nprint(json.dumps(out))\n")
    done = subprocess.run(
        [str(oneshot.BSH), str(oneshot.MAIN_BIN.parent / "python"), str(script), str(CHECKOUT)],
        input=json.dumps(cases), env=dict(os.environ, BENCH_HOME=str(home)),
        capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    assert [seen_by_agent(Path(p), home, b) for p, b in cases] == json.loads(done.stdout.strip().splitlines()[-1])

"""Multi-file edits through the advertised patch tool, using only a synthetic workspace."""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier

import pytest

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools import ConversationState, SurfaceContext, ToolContext, build_surface
from hermes.tools.files.patch import patch
from hermes.tools.files.write import write_file
from hermes.tools.registry import dispatch
from hermes.tools.registry.types import Mutation


def _ctx(tmp_path: Path) -> ToolContext:
    return ToolContext(Home.at(tmp_path / "profile"), tmp_path, {"HOME": str(tmp_path)}, Config({}), "s", "cli",
                       ConversationState())


def _edit(ctx: ToolContext, body: str, **args: str) -> dict:
    return json.loads(patch({"patch": body, **args}, ctx))


def test_conversation_edits_and_moves_in_one_call(tmp_path: Path) -> None:
    class Watch:
        def __init__(self) -> None:
            self.seen: list[Path] = []
            self.landed_paths: list[Path] = []

        def before(self, mutation: Mutation) -> None:
            assert mutation.tool == "patch"
            self.seen.append(mutation.path)

        def landed(self, path: Path) -> None:
            assert path in self.seen
            self.landed_paths.append(path)

    watch = Watch()
    ctx = replace(_ctx(tmp_path), mutations=watch)
    surface = build_surface(SurfaceContext("cli", "gpt-5", "openai", False, ctx.config, ctx.environ,
                                           enabled_toolsets=("file",)))
    schema = surface.served("patch")
    assert schema and "patch" in schema["parameters"]["properties"]
    body = """*** Begin Patch
*** Add File: draft
+First
+Second
+*** End Patch
*** Update File: ./draft
@@ First @@
+Middle
*** Move File: draft -> notes/done.txt
*** Update File: notes//done.txt
@@
-Second
+Final
*** End Patch"""
    result = json.loads(dispatch.run(ToolCall("1", "patch", json.dumps({"patch": body})), surface, ctx).outcome.content)
    assert result["success"] and "# Moved: " in result["diff"]
    draft, done = tmp_path / "draft", tmp_path / "notes/done.txt"
    assert result["files_created"] == [str(draft)]
    assert not draft.exists() and done.read_bytes() == b"First\nMiddle\nFinal\n*** End Patch"
    assert watch.seen == [draft, done] and set(watch.landed_paths) == set(watch.seen)
    saved = write_file({"path": "notes/done.txt", "content": "final"}, replace(ctx, mutations=None))
    assert json.loads(saved)["verified"]



@pytest.mark.parametrize("bad", [
    "*** Add File: ./draft\n+duplicate", "*** Delete File: missing",
    "*** Add File: held.txt\n+clobber", "*** Move File: draft -> held.txt",
    "*** Update File: held.txt\n@@\n-missing\n+change",
    "*** Update File: held.txt\n@@ old @@\n+ambiguous",
    "*** Add File: dir/x\n+file\n*** Add File: dir\n+other",
    "*** Add File: draft/.\n+directory", "*** Move File: draft -> ../other",
    "*** Delete File: .env", "*** Move File: draft -> AGENTS.md",
    "*** Add File: bad.json\n+{", "*** Add File: bad.toml\n+broken =",
    "*** Add File: //?/somefile\n+one", "*** Add File: bad\n+\udffe",
])
def test_failed_validation_leaves_first_file_and_every_neighbor_untouched(tmp_path: Path, bad: str) -> None:
    held = tmp_path / "held.txt"
    held.write_bytes(b"old old")
    response = _edit(_ctx(tmp_path), "*** Add File: draft\n+draft\n" + bad)
    assert response.get("error") and not response.get("success")
    assert list(tmp_path.iterdir()) == [held] and held.read_bytes() == b"old old"


def test_patch_preserves_format_and_does_not_claim_unseen_bytes(tmp_path: Path) -> None:
    file = tmp_path / "old"
    file.write_bytes(b"\xef\xbb\xbfone\r\ntwo\r\n")
    ctx = _ctx(tmp_path)
    assert _edit(ctx, "*** Update File: old\r\n-one\r\n+new\r\n")["success"]
    assert file.read_bytes() == b"\xef\xbb\xbfnew\r\ntwo\r\n"
    assert json.loads(write_file({"path": "old", "content": "replaced"}, ctx))["stale_write_blocked"]
    assert _edit(ctx, "*** Delete File: old\n*** Add File: ./old\n+\ufeffnew")["success"]
    assert file.read_bytes() == b"\xef\xbb\xbfnew"


@pytest.mark.platforms("posix")
def test_symlink_move_and_delete_preserve_target_and_refuse_protected_destinations(tmp_path: Path) -> None:
    link = tmp_path / "pointer"
    target = tmp_path / "target"
    target.write_text("keep")
    link.symlink_to("target")
    ctx = _ctx(tmp_path)
    refused = _edit(ctx, "*** Delete File: pointer\n*** Update File: pointer\n-keep\n+lost")
    assert "error" in refused and link.is_symlink() and target.read_text() == "keep"
    assert _edit(ctx, "*** Move File: pointer -> link")["success"]
    assert not link.exists() and (tmp_path / "link").is_symlink()
    assert _edit(ctx, "*** Delete File: link")["success"]
    assert target.read_text() == "keep" and not (tmp_path / "link").exists()
    link.symlink_to(ctx.home.path / "auth.json")
    assert "denied" in _edit(ctx, "*** Delete File: target\n*** Update File: pointer\n-old\n+new")["error"]
    assert target.read_text() == "keep"


def test_reverse_lock_order_still_has_only_one_winner(tmp_path: Path) -> None:
    start = Barrier(2, timeout=10)

    def add(names: str) -> bool:
        ctx = _ctx(tmp_path)
        start.wait()
        result = _edit(ctx, "\n".join(f"*** Add File: {name}\n+{names}" for name in names))
        return result["success"]

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(add, ["ab", "ba"]))
    assert sorted(results) == [False, True]
    assert (tmp_path / "a").read_text() == (tmp_path / "b").read_text() in ("ab", "ba")


@pytest.mark.parametrize("denied", [
    ".ssh/authorized_keys", ".aws/credentials", ".bashrc", ".npmrc", "report.docx", "cache.sqlite-wal",
    "profile/profiles/friend/auth.json", "profile/profiles/friend/vault/items", "profile/profiles/friend/.env",
])
def test_new_files_cannot_bypass_profile_or_binary_guards(tmp_path: Path, denied: str) -> None:
    ctx = _ctx(tmp_path)
    (tmp_path / "profile/profiles/friend/vault").mkdir(parents=True)
    result = _edit(ctx, f"*** Add File: draft\n+draft\n*** Add File: {denied}\n+{{}}")
    assert result["error"] and not (tmp_path / "draft").exists()
    assert json.loads(write_file({"path": denied, "content": "{}"}, ctx))["error"]
    assert not (tmp_path / denied).exists()


def test_scope_applies_to_both_move_endpoints_and_aliases(tmp_path: Path) -> None:
    safe = tmp_path / "workspace"
    safe.mkdir()
    protected = tmp_path / "held"
    protected.write_bytes(b"keep")
    ctx = replace(_ctx(tmp_path), environ={"HOME": str(tmp_path), "HERMES_WRITE_SAFE_ROOT": str(safe)})
    result = _edit(ctx, "*** Add File: workspace/draft\n+ok\n*** Move File: workspace/draft -> outside")
    assert "HERMES_WRITE_SAFE_ROOT" in result["error"] and not (safe / "draft").exists()
    assert _edit(ctx, "*** Add File: workspace/ok\n+yes")["success"]
    assert "error" in json.loads(patch({"path": "held", "old_string": "keep", "new_string": "bad"}, ctx))
    assert protected.read_bytes() == b"keep"

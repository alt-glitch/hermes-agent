"""Dispatch file operations through the conversation's terminal when it has its own filesystem.

The peer gets only operation data and the path policy. Never resolve, stat, lint with an external
tool, or observe mutations of a path from another filesystem on the controller. A remote path has
its own ledger key, scoped to the live terminal instance. Snapshot hashes travel both ways.
"""

import base64
import hashlib
import json
import os
import posixpath
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import cache, partial
from pathlib import Path
from typing import Unpack

from hermes.core import layout, units
from hermes.tools.device.backend import not_run
from hermes.tools.device.route import NOT_RUN_EXIT
from hermes.tools.exec.backends.contract import Finished
from hermes.tools.exec.environment import Environment, in_sandbox, where
from hermes.tools.files import batch, ledger, lint, patch, paths, posix, read, search, write
from hermes.tools.files.instruction_match import Instruction
from hermes.tools.files.review import Review, patterns
from hermes.tools.files.v4a import Kind, Operation, parse
from hermes.tools.files.worker import Expected, GuardSettings, PeerParams, PeerReply, PeerRequest
from hermes.tools.registry.types import ToolContext

# The interpreter the peer runs with there: `python3`, else `python` when it is Python 3 (main's
# `_exec_python_snippet` order). Never a stand-in that is no interpreter: Windows' Store alias (it only points at the
# Store) and macOS's /usr/bin/python3 without the command line tools (it opens their installer on the user's screen).
# The peer's source comes first on stdin (one base64 line) and the request after it, so the command line stays short
# (Windows caps one at 32,767 characters) and no shell or argument quoting touches the code.
_LAUNCH = """__hermes_peer='import base64, sys
if sys.version_info < (3, 9):
    print("__HERMES_NO_PYTHON__")
    sys.exit(127)
exec(compile(base64.b64decode(sys.stdin.buffer.readline()), "peer", "exec"))'
for __hermes_py in python3 python; do
  __hermes_at=$(command -v "$__hermes_py") || continue
  case $__hermes_at in */WindowsApps/*) continue ;; esac
  if [ "$__hermes_at" = /usr/bin/python3 ] && [ -d /System/Library ] && ! xcode-select -p >/dev/null 2>&1; then
    continue
  fi
  if [ "$__hermes_py" = python ] && ! "$__hermes_at" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null
  then continue; fi
  exec "$__hermes_at" -I -S -c "$__hermes_peer" "${HERMES_HOME:-$HOME/.hermes}"
done
echo __HERMES_NO_PYTHON__
exit 127"""
_NO_PYTHON = b"__HERMES_NO_PYTHON__"


@cache
def _source() -> bytes:
    code = "from __future__ import annotations\n" + "\n".join(
        Path(__file__).with_name(f"{name}.py").read_text(encoding="utf-8")
        for name in ("page", "instruction_match", "completion", "worker"))
    return base64.b64encode(code.encode("utf-8")) + b"\n"


def _sha(file: batch.File) -> str:
    return hashlib.sha256(file.data).hexdigest()


def _expected(file: batch.File | None) -> Expected:
    if file is None:
        return {"absent": True}
    if file.link:
        return {"link": file.link}
    if file.oversized:
        return {"oversized": list(file.oversized)}
    return {"sha": _sha(file)}


def _version(result: PeerReply, digest: str) -> ledger.Version:
    version = result.get("version")
    if not isinstance(version, list) or len(version) != 5:
        raise ValueError("The terminal backend returned no file identity.")
    dev, ino, size, mtime, ctime = version
    return dev, ino, size, mtime, ctime, bytes.fromhex(digest)


@dataclass(frozen=True, slots=True)
class Peer:
    env: Environment
    ctx: ToolContext

    def _key(self, path: Path) -> str:
        return f"remote:{self.env.snapshot}:{path}"

    def _name(self, raw: str) -> str:
        if denied := paths.nt_namespace_error(raw, "Access"):
            raise ValueError(denied)
        local = Path(raw)
        if self.env.staged_at is not None and local.is_absolute() \
                and (staged := in_sandbox(local, Path(os.fspath(self.ctx.home)), self.env.staged_at)) is not None:
            return staged
        if self.env.policy.backend == "docker" and self.env.policy.docker_mount_cwd_to_workspace \
                and local.is_relative_to(self.ctx.cwd):
            return posixpath.join("/workspace", *local.relative_to(self.ctx.cwd).parts)
        return raw

    def _guard(self) -> GuardSettings:
        roots = self.ctx.environ.get("HERMES_WRITE_SAFE_ROOT", "").split(os.pathsep)
        return {
            "env": sorted(layout.PROJECT_ENV_NAMES), "files": layout.CREDENTIAL_FILES,
            "dirs": ["skills/.hub", *(name for name, _, _ in paths._HERMES_DENIED_DIRS)],
            "instructions": patterns(self.ctx),
            "user_files": sorted(layout.HOME_CREDENTIAL_FILES | paths._SHELL_RC_NAMES),
            "user_dirs": paths._HOME_CREDENTIAL_DIRS, "system": paths._SENSITIVE_PREFIXES,
            "sockets": sorted(paths._SENSITIVE_EXACT), "roots": [self._name(root) for root in roots if root],
        }

    def request(self, action: str, raw: str, **params: Unpack[PeerParams]) -> PeerReply:
        ctx = self.ctx
        ctx.cancel.check()
        cwd = where(self.env, ctx.state)
        body: PeerRequest = {"action": action, "cwd": cwd, "path": self._name(raw), "guard": self._guard(), **params}
        timeout = units.seconds(3 if action == "complete" else 60)
        if self.env.python_peer and action != "search":   # a search runs ripgrep or grep there: shell commands
            done = self._run(_LAUNCH, timeout, _source() + json.dumps(body).encode("ascii"))
            if done.returncode == 127 and done.output.strip().endswith(_NO_PYTHON):
                self.env.python_peer = False   # none there: shell commands answer from now on (main's way)
            else:
                result = self._answer(done)
        if action == "search" or not self.env.python_peer:
            result = posix.respond(body, partial(self._shell, timeout))
        if result.get("error"):
            raise ValueError(str(result["error"]))
        if not isinstance(result.get("path"), str) or not posixpath.isabs(result["path"]):
            raise ValueError("The terminal backend did not resolve the file path.")
        return result

    def _run(self, script: str, timeout: units.Seconds, stdin: bytes | None) -> Finished:
        ctx = self.ctx
        done = self.env.backend.run(script, cwd="/", timeout=timeout, stop=lambda: ctx.cancel.is_set, stdin=stdin)
        ctx.cancel.check()
        if done.timed_out or done.interrupted:
            raise ValueError("File operation timed out or was interrupted in the terminal environment.")
        if done.returncode == NOT_RUN_EXIT and not_run(text := done.output.decode("utf-8", "replace")):
            raise ValueError(text.strip())
        return done

    def _answer(self, done: Finished) -> PeerReply:
        """The Python peer's reply."""
        if done.returncode:
            raise ValueError(f"File operation exited with code {done.returncode} in {self.env.backend.name}.")
        try:
            result = json.loads(done.output)
        except ValueError as exc:
            raise ValueError("The terminal backend returned an incomplete file response.") from exc
        if not isinstance(result, dict):
            raise ValueError("The terminal backend returned an invalid file response.")
        return result

    def _shell(self, timeout: units.Seconds, script: str, stdin: bytes | None) -> bytes:
        """Run one of `posix`'s scripts there; its stdout."""
        done = self._run(script, timeout, stdin)
        if done.returncode:
            raise ValueError(f"File operation exited with code {done.returncode} in {self.env.backend.name}.")
        return done.output

    def page(self, args: Mapping[str, object]) -> str:
        raw = str(args.get("path") or ".")
        ctx = self.ctx
        budget = read.Limits.of(ctx)
        offset, limit, tail = read._pagination(args, budget.lines)
        result = self.request("read", raw, offset=offset, limit=limit, tail=tail, budget=budget.characters,
                              length=budget.length,
                              binary=sorted(read.BINARY_EXTENSIONS))
        out = result["page"]
        if out.get("error") or out.get("is_directory"):
            return paths.dumps(out)
        path, offset = result["path"], result["offset"]
        key = self._key(Path(path))
        version = _version(result, result["sha"])
        before = version[:-1]
        if not ctx.programmatic and ledger.dedup(ctx).served.get((key, offset, limit)) == before:
            return read._stub_or_block(ctx, (key, offset, limit), raw)
        return paths.dumps(read._finish(out, key, path, offset, limit, before, ctx, remote=version))

    def search(self, args: Mapping[str, object]) -> str:
        raw = str(args.get("path") or ".")
        q = replace(search.Query.parse({**args, "path": "."}, self.ctx), path=raw)
        if q.target == "files":
            pattern = q.pattern.rsplit("/", 1)[-1]
            words, fetch, warning = ["--files", "-g", pattern if pattern.startswith("*") else "*" + pattern], \
                q.offset + q.limit + 1, None
            q = replace(q, mode="files_only")
        else:
            if not q.pattern:
                return paths.error("search_files is missing required argument(s): pattern.")
            words, fetch, warning = search.content_flags(q)
        multiline = "--multiline" in words
        result = self.request("search", raw, words=words, fetch=fetch, listing=q.mode == "files_only",
                              query={"target": q.target, "pattern": q.pattern, "mode": q.mode, "context": q.context,
                                     "file_glob": q.glob, "glob": words[2] if q.target == "files" else None,
                                     "multiline": multiline})
        rows = search._parsed(result["lines"], q, None, warning)
        if result.get("cut"):   # the output stopped at what the far side may send: there may be more
            rows["truncated"] = True
        if "matches" in rows:
            rows["matches"] = [(path, n, paths.redact_file_text(text, path, self.ctx))
                               for path, n, text in rows["matches"]]
        out = search._wire(rows)
        if result["omitted"]:
            out["_omitted"] = f"{result['omitted']} protected result(s) omitted."
        if self.ctx.programmatic and q.mode == "content":
            out["matches"] = [{"path": p, "line": n, "content": text} for p, n, text in rows.get("matches", [])]
        return paths.dumps(out)

    def _snapshot(self, raw: str, review: Review, *, entry: bool) -> tuple[Path, batch.File | None]:
        result = self.request("snapshot", raw, limit=batch._LIMIT, entry=entry)
        for record in result["review"]:
            if not isinstance(record, list) or len(record) != 3 or not all(isinstance(v, str) for v in record):
                raise ValueError("The terminal returned an invalid protected path.")
            review.targets.append(Instruction(*record))
        path = Path(result["path"])
        if result.get("absent"):
            return path, None
        if link := result.get("link"):
            return path, batch.File(link=link)
        if size := result.get("oversized"):
            dev, ino, count, mtime = size
            return path, batch.File(oversized=(dev, ino, count, mtime))
        return path, batch.File(base64.b64decode(result["data"], validate=True))

    def _known(self, path: Path, before: batch.File | None) -> bool:
        if before is None:
            return True
        stamp = self.ctx.state.read_stamps.get(self._key(path))
        return bool(stamp and stamp.baseline and not before.link and not before.oversized
                    and stamp.baseline[-1].hex() == _sha(before))

    def _publish(self, change: batch.Change, approved: Review) -> dict[str, str] | None:
        target, before, after = change.target, change.before, change.after
        op = target.op
        params: PeerParams = {"entry": op.kind != Kind.UPDATE, "resolved": str(target.path),
                              "expected": _expected(before), "approved": approved.targets}
        if after is not None:
            params["data"] = base64.b64encode(after.data).decode("ascii")
        elif target.destination is not None and op.destination is not None:
            params["destination"] = self._name(op.destination)
            params["resolved_destination"] = str(target.destination)
        result = self.request("apply", op.path, **params)
        if target.destination is None:
            write.record_edit(self.ctx, target.path, before.text if before else "", after.text if after else "",
                              host=False)
        known = self._known(target.path, before)
        for name in target.paths():
            key = self._key(name)
            self.ctx.state.read_stamps.pop(key, None)
            ledger.forget_served(self.ctx, key)
        file = before if target.destination else after
        if known and file:
            key = self._key(target.destination or target.path)
            version = _version(result, _sha(file))
            self.ctx.state.read_stamps[key] = ledger.Seen(read_mtime=version[3], baseline=version)
        if after is not None:
            if target.path.suffix.lower() in lint.INPROC:
                return lint.verdict(target.path, before.text if before else None, after.text, self.ctx)
            return {"status": "skipped", "message": "External linter unavailable on this backend."}
        return None

    def apply_batch(self, body: str) -> str:
        review = Review()
        targets: list[batch.Target] = []
        snapshots: dict[Path, batch.File | None] = {}
        for op in parse(body):
            batch.check_header(op.path)
            path, file = self._snapshot(op.path, review, entry=op.kind != Kind.UPDATE)
            snapshots.setdefault(path, file)
            dest = None
            if op.destination:
                batch.check_header(op.destination)
                dest, other = self._snapshot(op.destination, review, entry=True)
                snapshots.setdefault(dest, other)
            targets.append(batch.Target(op, path, dest))
        if denied := review.refusal(self.ctx):
            return paths.error(denied)
        return paths.dumps(batch.run(targets, self.ctx, snapshots.__getitem__, lambda c: self._publish(c, review)))

    def edit(self, args: Mapping[str, object], *, replace_text: bool) -> str:
        raw = args.get("path")
        if not isinstance(raw, str) or not raw:
            return paths.error("path required")
        review = Review()
        path, before = self._snapshot(raw, review, entry=False)
        resolved = str(path)
        if before and (before.link or before.oversized):
            raise ValueError("Cannot edit a link or a file over the patch read limit.")
        if denied := write.binary_refusal(path, existing=before is not None):
            return paths.error(denied)
        established = before.text if before else ""
        if replace_text:
            old, new = args.get("old_string"), args.get("new_string")
            if not isinstance(old, str) or not isinstance(new, str):
                return paths.error("old_string and new_string required")
            if before is None:
                return paths.error(f"Failed to read file: {resolved}", success=False)
            text, err, _ = patch.replace(established, old, new, bool(args.get("replace_all")))
            if text is None:
                return paths.dumps(patch._miss(resolved, established, old, new, err or ""))
        else:
            if not self._known(path, before):
                return paths.error(f"Read the full current contents of {raw} before overwriting it or use patch.",
                                   stale_write_blocked=True, path=raw, resolved_path=resolved)
            text = str(args["content"])
            if write._display_text(text):
                return paths.error("Refusing to write internal read_file display text as file content.")
        if refusal := write.refusal(path, text):
            return paths.error(refusal)
        if ending := write.line_ending(established):
            text = write.with_ending(text, ending)
        data = text.encode()
        if before and before.data.startswith(b"\xef\xbb\xbf") and not data.startswith(b"\xef\xbb\xbf"):
            data = b"\xef\xbb\xbf" + data
        target = batch.Target(Operation(Kind.UPDATE, raw), path, None)
        if denied := review.refusal(self.ctx):
            return paths.error(denied)
        verdict = self._publish(batch.Change(target, before, batch.File(data), ""), review)
        out = {"lint": verdict, "resolved_path": resolved, "files_modified": [resolved]}
        if replace_text:
            diff = paths.redact_file_text(batch._diff(path, established, text), resolved, self.ctx)
            return paths.dumps({"success": True, "diff": diff, **out})
        return paths.dumps({"bytes_written": len(data), "dirs_created": True, "verified": True, **out})

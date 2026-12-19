"""search_files: ripgrep over the conversation's working directory, by content (regex) or by file
name (glob), paginated, with the "complete" sentence that says whether hidden or gitignored files
hold more."""

import fnmatch
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.core import platform
from hermes.core.scalars import parse_int
from hermes.tools.exec import child_environ, run_bounded, run_text
from hermes.tools.files.paths import dumps, error, expand, nt_namespace_error, read_block_error, redact_file_text
from hermes.tools.files.routing import route
from hermes.tools.registry.types import ToolContext

PRUNE_DIRS = (".archive", ".backups", ".cache", ".git", ".gradle", ".hg", ".m2", ".mypy_cache", ".next", ".nox", ".npm",
              ".nuget", ".nuxt", ".parcel-cache", ".pnpm-store", ".pytest_cache", ".ruff_cache", ".svelte-kit", ".svn",
              ".tox", ".Trash", ".turbo", ".venv", ".yarn", "__pycache__", "backup", "backups", "build", "coverage",
              "dist", "dist-packages", "node_modules", "out", "site-packages", "target", "third_party", "vendor",
              "venv")
_MATCH = re.compile(r"^([A-Za-z]:)?(.*?):(\d+):(.*)$")
_CONTEXT = re.compile(r"^(.*?)-(\d+)-(.*)$")
_MODE_FLAGS = {"files_only": "-l", "count": "-c"}
_PREVIEW = 500
_ZERO_PROBES = (
    (["-i"], "0 exact matches, but {total} case-insensitive match(es) in {n} file(s): {paths} — the pattern's "
             "casing may be wrong."),
    (["--hidden", "--no-ignore"], "0 matches in visible files, but {total} match(es) in {n} hidden or gitignored "
                                  "file(s): {paths} — these are excluded by default."),
    (["-F"], "0 regex matches, but {total} literal match(es) in {n} file(s): {paths} — the pattern contains regex "
             "metacharacters that likely need escaping (or pass a simpler substring)."))


@dataclass(frozen=True, slots=True)
class Query:
    """One call's arguments, parsed once (legacy `grep`/`find` targets mapped to content/files)."""
    pattern: str
    target: str
    path: str          # as given (`~` expanded): rg prints match paths relative to it
    glob: str | None
    limit: int
    offset: int
    mode: str
    context: int

    @classmethod
    def parse(cls, args: Mapping[str, Any], ctx: ToolContext) -> Query:
        target = {"grep": "content", "find": "files"}.get(args.get("target", "content"), args.get("target", "content"))
        path = args.get("path", ".")
        path = "." if path is None or (isinstance(path, str) and not path.strip()) else path
        return cls(args.get("pattern") or "", target, expand(path, ctx), args.get("file_glob") or None,
                   max(1, parse_int(args.get("limit", 50), 50)), max(0, parse_int(args.get("offset", 0), 0)),
                   args.get("output_mode", "content"), parse_int(args.get("context", 0), 0))


def _prune_globs() -> list[str]:
    return [arg for name in sorted(PRUNE_DIRS) for prefix in ("", "**/") for arg in ("--glob", f"!{prefix}{name}/**")]


def _rows(rg: str, words: list[str], q: Query, ctx: ToolContext, fetch: int) -> tuple[int, list[str], str]:
    code, out, err = run_bounded([rg, *words, "--", q.path], cwd=str(ctx.workdir), env=child_environ(ctx.environ),
                                 max_lines=fetch,
                                 timeout=60)
    return code, out, err


def content_flags(q: Query) -> tuple[list[str], int, str | None]:
    words = ["--line-number", "--no-heading", "--with-filename"]
    if q.mode not in _MODE_FLAGS:
        words += ["--max-columns", "2000", "--max-columns-preview"]
    multiline = "\n" in q.pattern or bool(re.search(r"(?<!\\)(?:\\\\)*\\n", q.pattern))
    words += (["--multiline"] if multiline else []) + (["-C", str(q.context)] if q.context > 0 else [])
    words += (["--glob", q.glob] if q.glob else []) + ([_MODE_FLAGS[q.mode]] if q.mode in _MODE_FLAGS else [])
    fetch = q.limit + q.offset + 1 + (200 if q.context > 0 else 0)
    warning = ("Pattern contains \\n — multiline mode (-U) was enabled automatically so the regex can match across "
               "line boundaries.") if multiline else None
    return [*words, "-e", q.pattern], fetch, warning


def _content(rg: str, q: Query, ctx: ToolContext) -> dict[str, Any]:
    words, fetch, warning = content_flags(q)
    code, lines, err = _rows(rg, words, q, ctx, fetch)
    limit_reason = "search_timeout" if code == 124 else None
    if code == 2 and not lines:
        return {"error": f"Search failed: {err.strip() or 'Search error'}", "total_count": 0}
    if code == 2 and (first := next((ln.strip() for ln in err.splitlines() if ln.startswith("rg: ")), None)):
        note = f"The search reported errors for some paths; results may be incomplete ({first})."
        warning = f"{note} {warning}" if warning else note
    return _parsed([ln for ln in lines if ln.strip()], q, limit_reason, warning)


def _parsed(lines: list[str], q: Query, limit_reason: str | None, warning: str | None) -> dict[str, Any]:
    more = bool(limit_reason)
    if q.mode == "files_only":
        return {"files": lines[q.offset:q.offset + q.limit], "total_count": len(lines),
                "truncated": len(lines) > q.offset + q.limit or more, "limit_reason": limit_reason, "warning": warning}
    if q.mode == "count":
        counts: dict[str, int] = {}
        for line in lines[:q.offset + q.limit]:
            name, _, n = line.rpartition(":")
            if n.isdigit():
                counts[name] = int(n)
        return {"counts": dict(list(counts.items())[q.offset:]), "total_count": sum(counts.values()),
                "truncated": len(lines) > q.offset + q.limit or more, "limit_reason": limit_reason, "warning": warning}
    matches = []
    for line in lines:
        m = _MATCH.match(line) if line != "--" else None
        c = _CONTEXT.match(line) if m is None and q.context > 0 and line != "--" else None
        if m:
            matches.append(((m.group(1) or "") + m.group(2), int(m.group(3)), m.group(4)[:_PREVIEW]))
        elif c:
            matches.append((c.group(1), int(c.group(2)), c.group(3)[:_PREVIEW]))
    return {"matches": matches[q.offset:q.offset + q.limit], "total_count": len(matches),
            "truncated": len(matches) > q.offset + q.limit or more, "limit_reason": limit_reason, "warning": warning}


def _gitignored(paths: list[str], root: str, ctx: ToolContext) -> set[str]:
    """`git check-ignore`; the repo's own `core.fsmonitor` program is overridden, never run."""
    git = platform.which("git", platform.Search.for_child(ctx.environ, parent=ctx.environ), cwd=ctx.workdir)
    if not git or not paths:
        return set()
    base = [git, "-c", "core.fsmonitor=false", "-C", root]
    env = child_environ(ctx.environ)
    try:
        if run_text([*base, "rev-parse", "--is-inside-work-tree"], cwd=str(ctx.workdir), env=env, timeout=10,
                    merge=False)[0] != 0:
            return set()
        out = run_text([*base, "check-ignore", "--stdin"], cwd=str(ctx.workdir), env=env, timeout=10,
                       stdin="\n".join(paths).encode(), merge=False)[1]
    except OSError:
        return set()
    return set(out.splitlines())


def _dirs(glob: str, q: Query, ctx: ToolContext) -> list[str]:
    """Matching directories, spelled as `find <path>` prints them (`rg --files` lists files only,
    so empty directories would be invisible); hidden directories pruned as rg prunes them."""
    root, found = os.path.join(ctx.workdir, q.path), []
    for top, dirnames, _ in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        rel = os.path.relpath(top, root)
        found += [os.path.join(q.path, d) if rel == "." else os.path.join(q.path, rel, d)
                  for d in dirnames if fnmatch.fnmatchcase(d, glob)]
    ignored = _gitignored(found, q.path, ctx)
    return [d for d in found if d not in ignored]


def _files(rg: str, q: Query, ctx: ToolContext) -> dict[str, Any]:
    name = q.pattern.split("/")[-1] if q.pattern.startswith("**/") or "/" in q.pattern else q.pattern
    glob = f"*{name}" if "/" not in name and not name.startswith("*") else name
    fetch = q.limit + q.offset + 1
    code, lines, err = _rows(rg, ["--files", "-g", glob], q, ctx, fetch)
    if code not in (0, 1, 124):
        return {"error": f"File search failed while running ripgrep: {err.strip() or 'no diagnostics'}",
                "total_count": 0}
    files = [ln for ln in lines if ln]
    if code != 124 and (dirs := _dirs(glob, q, ctx)):
        known = set(files)
        merged = files + [d for d in dirs if d not in known]
        stamp = {p: int(os.stat(os.path.join(ctx.workdir, p)).st_mtime) if os.path.exists(os.path.join(ctx.workdir, p))
                 else 0 for p in merged}
        files = sorted(merged, key=lambda p: stamp[p], reverse=True)
    return {"files": files[q.offset:q.offset + q.limit], "total_count": len(files),
            "truncated": len(files) > q.offset + q.limit or code == 124,
            "limit_reason": "search_timeout" if code == 124 else None}


def _zero_hint(rg: str, q: Query, ctx: ToolContext) -> str | None:
    """A bare zero gives the model nothing to act on: try case, hidden/ignored and literal readings."""
    for flags, template in _ZERO_PROBES:
        if flags == ["-F"] and not re.search(r"[.\[\](){}?*+^$\\|]", q.pattern):
            continue
        extra = _prune_globs() if flags[0] == "--hidden" else []
        words = [*flags, "--count-matches", *(["--glob", q.glob] if q.glob else []), *extra, "-e", q.pattern]
        _, lines, _ = run_bounded([rg, *words, "--", q.path], cwd=str(ctx.workdir), env=child_environ(ctx.environ),
                                  max_lines=50, timeout=30, keep_stderr=False)
        hits = [(p, int(n)) for p, _, n in (ln.rpartition(":") for ln in lines) if n.isdigit()]
        if total := sum(n for _, n in hits):
            paths = ", ".join(p for p, _ in hits[:5]) + (f" (+{len(hits) - 5} more)" if len(hits) > 5 else "")
            return template.format(total=total, n=len(hits), paths=paths)
    return None


def _wire(raw: dict[str, Any]) -> dict[str, Any]:
    """The result in the key order the model has always seen; 5+ matches become one path-grouped block."""
    out: dict[str, Any] = {"total_count": raw.get("total_count", 0)}
    matches = raw.get("matches") or []
    if len(matches) >= 5:
        rows, current = [], None
        for path, line, content in matches:
            if path != current:
                rows.append(path)
                current = path
            rows.append(f"  {line}: {content.rstrip()}")
        out["matches_format"] = ("path-grouped: each file path on its own line, followed by indented "
                                 "'<line>: <content>' rows for matches in that file")
        out["matches_text"] = "\n".join(rows)
    elif matches:
        out["matches"] = [{"path": p, "line": n, "content": c} for p, n, c in matches]
    for key in ("files", "counts"):
        if raw.get(key):
            out[key] = raw[key]
    if raw.get("truncated"):
        out["truncated"] = out["total_count_is_lower_bound"] = True
    out.update({k: raw[k] for k in ("limit_reason", "warning", "error") if raw.get(k)})
    return out


def _complete(rg: str, q: Query, raw: dict[str, Any], out: dict[str, Any], ctx: ToolContext) -> None:
    """Say a first-page, untruncated content search is the whole answer, and whether hidden or
    gitignored files (outside dependency/build trees) match too."""
    if out.get("error") or out.get("warning") or out.get("_omitted"):
        return
    if q.mode == "count":
        out["counts"] = dict(sorted(raw["counts"].items(), key=lambda kv: (-kv[1], kv[0])))
        visible, shown = {p for p, n in raw["counts"].items() if n > 0}, f"{raw['total_count']} matching lines in "
    elif q.mode == "files_only":
        visible, shown = set(raw["files"]), ""
    else:
        visible, shown = {m[0] for m in raw["matches"]}, f"{raw['total_count']} result rows in "
    note = f"Complete: {shown}{len(visible)} files in the requested search scope under {q.path}"
    words = ["--hidden", "--no-ignore", "--count", "--with-filename", *(["--glob", q.glob] if q.glob else []),
             *_prune_globs(), "-e", q.pattern]
    code, lines, _ = run_bounded([rg, *words, "--", q.path], cwd=str(ctx.workdir), env=child_environ(ctx.environ),
                                 max_lines=1000, timeout=30, keep_stderr=False)
    if code not in (0, 1) or len(lines) >= 1000:
        note += ". Hidden and gitignored files were not verified."
    else:
        everywhere = [p for p, _, n in (ln.rpartition(":") for ln in lines) if n.isdigit()]
        if any(read_block_error(p, ctx.workdir / p, ctx) for p in everywhere):
            return
        skipped = sorted(p for p in everywhere if p not in visible)
        note += (" (hidden and gitignored files checked too, except dependency/build trees such as .git, node_modules, "
                 ".venv, build, dist, vendor): " + ("none match among the additional files checked." if not skipped
                 else f"{len(skipped)} more file(s) match there, not shown: " + ", ".join(skipped[:5])
                 + (" (+more)" if len(skipped) > 5 else "")))
    out["complete"] = note


def _not_found(path: str, ctx: ToolContext) -> dict[str, Any]:
    parent, name = os.path.dirname(path) or ".", os.path.basename(path)
    message = f"Path not found: {path}"
    if name and os.path.isdir(ctx.workdir / parent):
        lq = name.lower()
        near = [os.path.join(parent, e) for e in sorted(os.listdir(ctx.workdir / parent))[:20]
                if not e.startswith(".") and (lq in e.lower() or e.lower() in lq or e.lower().startswith(lq[:3]))]
        if near:
            message += ". Similar paths: " + ", ".join(near[:5])
    return {"error": message, "total_count": 0}


def search_files(args: Mapping[str, Any], ctx: ToolContext) -> str:
    if (result := route("search", args, ctx)) is not None:
        return result
    q = Query.parse(args, ctx)
    if q.target != "files" and not q.pattern:
        return error("search_files is missing required argument(s): pattern. The tool was NOT invoked. A content "
                     "search needs text or a regex to look for; to list files use target='files'.")
    if nt := nt_namespace_error(q.path, "Search"):
        return error(nt)
    root = ctx.workdir / q.path
    if blocked := read_block_error(str(root.resolve()), root.resolve(), ctx):
        return error(blocked)
    rg = platform.which("rg", platform.Search.for_child(ctx.environ, parent=ctx.environ), cwd=ctx.workdir)
    if not os.path.exists(root):
        return dumps(_wire(_not_found(q.path, ctx)))
    if rg is None:
        return dumps(_wire({"error": "Content search requires ripgrep (rg). Install ripgrep: "
                                     "https://github.com/BurntSushi/ripgrep#installation", "total_count": 0}))
    raw = _files(rg, q, ctx) if q.target == "files" else _content(rg, q, ctx)
    return dumps(_finish(rg, q, raw, ctx))


def _finish(rg: str, q: Query, raw: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    if q.target == "content" and not raw.get("error") and not raw.get("total_count") and not raw.get("matches") \
            and not raw.get("files") and not raw.get("counts") and (hint := _zero_hint(rg, q, ctx)):
        raw["warning"] = f"{raw['warning']} {hint}" if raw.get("warning") else hint
    allowed = [m for m in raw.get("matches", []) if not read_block_error(m[0], ctx.workdir / m[0], ctx)]
    omitted = len(raw.get("matches", [])) - len(allowed)
    if "matches" in raw:
        raw["matches"] = [(p, n, redact_file_text(c, p, ctx)) for p, n, c in allowed]
    out = _wire(raw)
    if ctx.programmatic and not out.get("error"):  # code iterates the rows: they are always there
        if q.target == "files":
            out.setdefault("files", [])
        elif q.mode == "content":
            out["matches"] = [{"path": p, "line": n, "content": c} for p, n, c in raw.get("matches") or []]
    if omitted:
        out["_omitted"] = (f"{omitted} result(s) omitted because they target credential, token, cache, or "
                           "secret-bearing environment files.")
    if out.get("truncated"):
        out["_hint"] = (f"Results truncated. Use offset={q.offset + q.limit} to see more, or narrow with a more "
                        "specific pattern or file_glob.")
    elif q.target == "content" and q.offset == 0 and not ctx.programmatic:
        _complete(rg, q, raw, out, ctx)
    return out

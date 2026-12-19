"""The file peer's actions answered with POSIX shell commands, where the terminal has no Python 3.

`main`'s file tools on a sandbox, a remote host or the user's computer need only a POSIX shell and its usual
commands (tools/file_operations.py `ShellFileOperations`: stat, wc, head, sed, cut, base64): a slim image, a host
without Python or a Windows Git Bash still reads its files. Where the Python peer (`worker.py`) cannot run, the same
requests are answered here, from facts shell commands gather there; every decision is made by the code the Python
peer runs (`worker.Guard`, `page.assemble`), here on this side.

Two exchanges per request: the first gathers what the guard decides on (the home, the Hermes homes and profiles,
the resolved path), the second runs the action on the path the guard allowed, so nothing is read before it is.
Every answer travels as base64 (`LC_ALL=C`, binary-safe through a merged stdout and the Desktop's text channel).
"""

import base64
import hashlib
import posixpath
import re
import shlex
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath

from hermes.tools.files import page
from hermes.tools.files.completion import completion_plan, pick
from hermes.tools.files.instruction_match import instruction
from hermes.tools.files.worker import Expected, Guard, PeerReply, PeerRequest, expand

# A script and its stdin, run there -> its stdout (raises ValueError when it could not run).
type Run = Callable[[str, bytes | None], bytes]

# Shell helpers every script starts with. `__hr` resolves an absolute path as pathlib's `resolve()` does (the part
# that exists, links followed, the rest appended); `__hv` is `lstat`'s identity (device, inode, size, mtime, ctime:
# GNU/busybox `stat -c`, else BSD's `stat -f`); `__hs` a SHA-256 by whichever tool is there.
_PRELUDE = r"""export LC_ALL=C
__hr() {
  __p=$1 __rest= __n=0
  while :; do
    while [ "$__p" != / ] && [ ! -e "$__p" ] && [ ! -L "$__p" ]; do
      __rest=/${__p##*/}$__rest; __p=${__p%/*}; [ -n "$__p" ] || __p=/
    done
    if [ -L "$__p" ] && [ "$__n" -lt 40 ]; then
      __t=$(readlink -- "$__p"); __n=$((__n + 1))
      case $__t in /*) __p=$__t ;; *) __p=${__p%/*}/$__t ;; esac
      continue
    fi
    break
  done
  if [ -d "$__p" ]; then __p=$(cd -P -- "$__p" 2>/dev/null && pwd -P)
  else __d=$(cd -P -- "${__p%/*}/" 2>/dev/null && pwd -P); __p=${__d%/}/${__p##*/}; fi
  printf '%s%s\n' "${__p%/}" "$__rest"
}
__hv() { stat -c '%d %i %s %Y %Z' -- "$1" 2>/dev/null || stat -f '%d %i %z %m %c' -- "$1" 2>/dev/null; }
__hs() {
  { sha256sum -- "$1" 2>/dev/null || shasum -a 256 -- "$1" 2>/dev/null || openssl dgst -sha256 -r -- "$1"; } |
    { read -r __h __rest; printf '%s\n' "$__h"; }
}
__hk() { if [ -d "$1" ]; then echo d; elif [ -L "$1" ] && [ ! -e "$1" ]; then echo l
         elif [ ! -e "$1" ]; then echo m; elif [ -f "$1" ] && [ ! -L "$1" ]; then echo f; else echo o; fi; }
__hl() { for __e in "$1"/* "$1"/.[!.]* "$1"/..?*; do
           [ -e "$__e" ] || [ -L "$__e" ] || continue
           if [ -d "$__e" ]; then printf 'd%s\0' "${__e##*/}"; else printf 'f%s\0' "${__e##*/}"; fi
         done; }
"""


def _run(run: Run, script: str, stdin: bytes | None = None) -> bytes:
    return run(script, stdin)


def _script(*lines: str) -> str:
    return _PRELUDE + "\n".join(lines) + "\n"


def _sections(out: bytes, marker: str) -> list[bytes]:
    """The sections a script printed between *marker* lines, each base64."""
    text = out.decode("ascii", "replace")
    parts = text.split(marker + "\n")
    if len(parts) < 3:
        raise ValueError("The terminal backend returned an incomplete file response.")
    try:
        return [base64.b64decode("".join(part.split()), validate=True) for part in parts[1:-1]]
    except ValueError as exc:
        raise ValueError("The terminal backend returned an invalid file response.") from exc


def _emit(marker: str, *commands: str) -> list[str]:
    """Lines printing each command's stdout as one base64 section between *marker* lines."""
    lines = [f"echo {marker}"]
    for command in commands:
        lines += [f"{{ {command}; }} 2>/dev/null | base64", f"echo {marker}"]
    return lines


def _version(raw: bytes) -> list[int]:
    try:
        dev, ino, size, mtime, ctime = (int(field) for field in raw.split())
    except ValueError as exc:
        raise ValueError("The terminal could not stat the file.") from exc
    return [dev, ino, size, mtime * 1_000_000_000, ctime * 1_000_000_000]


class _Resolved:
    """`resolve` over the paths the first exchange resolved there: the nearest resolved ancestor, the rest appended
    (nothing below it exists or is a link, or it would have been resolved itself)."""

    def __init__(self, pairs: Mapping[str, str]) -> None:
        self._known = {PurePosixPath(key): PurePosixPath(value) for key, value in pairs.items()}

    def __call__(self, path: Path) -> Path:
        pure = PurePosixPath(path)
        for ancestor in (pure, *pure.parents):
            if (found := self._known.get(ancestor)) is not None:
                rest = pure.relative_to(ancestor).parts
                return Path(posixpath.normpath(str(found.joinpath(*rest))))
        return Path(posixpath.normpath(str(pure)))


def _guard(request: PeerRequest, run: Run) -> tuple[Guard, str, str]:
    """The first exchange: what `worker.Guard.here` reads there, gathered by the shell, and what the request's path
    resolves to there (`d` directory, `f` regular file, `m` missing, `l` dangling link, `o` anything else)."""
    settings, marker = request["guard"], f"__HERMES_{uuid.uuid4().hex}"
    cwd, raw = request["cwd"], request["path"]
    keys = [raw, *(name for name in (request.get("destination"),) if isinstance(name, str)), *settings["roots"]]
    lines = [
        f"__hc={shlex.quote(cwd)}",
        'cd -- "$__hc" || exit 3',
        'case ${HERMES_HOME-} in "") __hp=$HOME/.hermes ;; *) __hp=$HERMES_HOME ;; esac',
        '__hroot=$(__hr "$__hp")',
        'case ${__hroot%/*} in */profiles) __hroot=${__hroot%/*}; __hroot=${__hroot%/*}; : "${__hroot:=/}" ;; esac',
        '__hdir=$(__hr "$HOME/.hermes")',
        "__hkey() { case $1 in '~') printf '%s\\n' \"$HOME\" ;; '~/'*) printf '%s/%s\\n' \"$HOME\" \"${1#'~/'}\" ;;"
        " /*) printf '%s\\n' \"$1\" ;; *) printf '%s/%s\\n' \"$__hc\" \"$1\" ;; esac; }",
        "__hpair() { printf '%s\\0%s\\0' \"$1\" \"$(__hr \"$1\")\"; }",
        "__hhomes() {",
        '  printf "%s\\0%s\\0" "$__hroot" "$__hdir"',
        '  for __b in "$__hroot" "$__hdir"; do [ -d "$__b/profiles" ] || continue',
        '    for __e in "$__b"/profiles/* "$__b"/profiles/.[!.]* "$__b"/profiles/..?*; do',
        '      [ -d "$__e" ] && printf "%s\\0" "$(__hr "$__e")"; done; done',
        "}",
        "__hpairs() {",
        '  __hpair "$HOME"; __hpair "$__hc"',
        f"  for __k in {' '.join(shlex.quote(k) for k in keys)}; do __a=$(__hkey \"$__k\")",
        '    __hpair "$__a"; __hpair "${__a%/*}"; done',
        "}",
        *_emit(marker, 'printf %s "$HOME"', "__hhomes", "__hpairs",
               f'__hk "$(__hr "$(__hkey {shlex.quote(raw)})")"', 'printf %s "$__hp"'),
    ]
    home, homes, pairs, kind, profile = _sections(_run(run, _script(*lines)), marker)
    found = pairs.decode("utf-8", "surrogateescape").split("\0")[:-1]
    resolve = _Resolved(dict(zip(found[::2], found[1::2], strict=True)))
    there = tuple(dict.fromkeys(Path(h) for h in homes.decode("utf-8", "surrogateescape").split("\0")[:-1]))
    where = Path(home.decode("utf-8", "surrogateescape"))
    # `~` and `~/...` as the first exchange read them there (`__hkey`); a `~name` stays a name, as the shell left it.
    guard = Guard(settings, where, there, Path(cwd), resolve, instruction, lambda raw: expand(raw, where))
    return guard, kind.decode("ascii", "replace").strip(), profile.decode("utf-8", "surrogateescape")


def _read(path: Path, request: PeerRequest, kind: str, run: Run) -> PeerReply:
    marker, q = f"__HERMES_{uuid.uuid4().hex}", shlex.quote(str(path))
    if kind == "d":
        names = _sections(_run(run, _script(*_emit(marker, f"__hl {q}"))), marker)[0].decode("utf-8", "surrogateescape")
        entries = sorted(((row[0] == "d", row[1:]) for row in names.split("\0")[:-1]),
                         key=lambda entry: (not entry[0], entry[1]))
        rows = [f"{path}: {len(entries)} entries"]
        rows.extend(name + ("/" if is_dir else "") for is_dir, name in entries[:500])
        return {"page": {"path": str(path), "is_directory": True, "total_entries": len(entries),
                         "content": "\n".join(rows)[:request["budget"]], "truncated": len(entries) > 500}}
    if kind in ("m", "l"):
        if kind == "l":
            return {"page": page.not_regular(str(path))}
        names = _sections(_run(run, _script(*_emit(marker, f"__hl {shlex.quote(str(path.parent))}"))), marker)[0]
        listing = sorted(row[1:] for row in names.decode("utf-8", "surrogateescape").split("\0")[:-1]
                         if not row[1:].startswith("."))
        return {"page": page.missing(str(path), listing)}
    if kind != "f":
        raise ValueError(f"Expected a regular file: {path}")
    if path.suffix.lower() in request["binary"]:
        raise ValueError(f"Cannot read binary file '{path}' ({path.suffix.lower()}).")
    offset, limit, length = request.get("offset") or 1, request["limit"], request["length"]
    tail = request.get("tail") or 0
    clamp = 4 * length + 1
    lines = [
        f"__f={q}",
        "__nl=$(wc -l < \"$__f\" | tr -d ' ')",
        "__last=$(tail -c 1 -- \"$__f\" | od -An -tx1 | tr -d ' \\n')",
        "__size=$(wc -c < \"$__f\" | tr -d ' ')",
        "__total=$__nl; [ \"$__size\" -gt 0 ] && [ \"$__last\" != 0a ] && __total=$((__total + 1))",
        f"__off={offset}",
        f"[ {tail} -gt 0 ] && {{ __off=$((__total - {tail} + 1)); [ \"$__off\" -ge 1 ] || __off=1; }}",
        f"__end=$((__off + {limit} - 1))",
        *_emit(marker, '__hv "$__f"', "echo $__off", 'head -c 1000 -- "$__f"',
               f"sed -n \"${{__off}},${{__end}}p\" -- \"$__f\" | cut -b 1-{clamp}", "echo $__nl",
               'tail -c 1 -- "$__f"', '__hs "$__f"', '__hv "$__f"'),
    ]
    before, start, sample, body, newlines, last, digest, after = _sections(_run(run, _script(*lines)), marker)
    version = _version(before)
    if page.looks_binary(sample):
        return {"page": page.assemble(page.Found(version[2], sample, [], 0, b""), offset, limit, length)}
    start_line = int(start.strip() or offset)
    rows = [line + b"\n" for line in body.split(b"\n")]
    if rows and rows[-1] == b"\n" and body.endswith(b"\n"):
        rows.pop()
    found = page.assemble(page.Found(version[2], sample, rows if body else [], int(newlines.strip() or 0), last),
                          start_line, limit, length)
    if found.get("error"):
        return {"page": found}
    if _version(after) != version:
        raise ValueError("File changed during read. Read it again.")
    sha = digest.decode("ascii", "replace").strip()
    if len(sha) != 64:
        raise ValueError("The terminal has no SHA-256 tool (sha256sum, shasum or openssl).")
    return {"page": found, "offset": start_line, "version": version, "sha": sha}


def _snapshot(path: Path, limit: int, run: Run) -> PeerReply:
    """`worker._snapshot`: a link's target, absent, the identity of a file over *limit*, else its bytes."""
    marker, q = f"__HERMES_{uuid.uuid4().hex}", shlex.quote(str(path))
    lines = [
        f"__f={q}",
        'if [ -L "$__f" ]; then __k=L; elif [ ! -e "$__f" ]; then __k=A',
        'elif [ -f "$__f" ]; then __k=F; else __k=O; fi',
        'set -- $(__hv "$__f"); __size=${3:-0}',
        f'[ "$__k" = F ] && [ "$__size" -gt {limit} ] && __k=S',
        *_emit(marker, 'printf %s "$__k"', 'readlink -- "$__f"', '__hv "$__f"',
               f'[ "$__k" = F ] && head -c {limit + 1} -- "$__f"', '__hv "$__f"'),
    ]
    kind, link, before, data, after = _sections(_run(run, _script(*lines)), marker)
    match kind:
        case b"L":
            return {"link": link.decode("utf-8", "surrogateescape").removesuffix("\n")}
        case b"A":
            return {"absent": True}
        case b"S":
            return {"oversized": _version(before)[:4]}
        case b"F":
            pass
        case _:
            raise ValueError(f"Expected a regular file: {path}")
    if len(data) > limit or _version(after) != _version(before):
        raise ValueError("File changed during read. Read it again.")
    if b"\x00" in data[:8192]:
        raise ValueError(f"Cannot patch binary file: {path}")
    return {"data": base64.b64encode(data).decode("ascii")}


# `worker._matches` in the shell: whether the entry at "$1" is still what the caller saw ("$2": absent, link, size,
# sha; "$3": the link's target, the identity "dev ino size mtime", or the digest).
_MATCHES = r"""__hm() {
  case $2 in
    absent) [ ! -e "$1" ] && [ ! -L "$1" ] ;;
    link) [ -L "$1" ] && [ "$(readlink -- "$1")" = "$3" ] ;;
    size) [ -f "$1" ] && [ ! -L "$1" ] && set -- "$1" "$2" "$3" $(__hv "$1") && [ "$4 $5 $6 $7" = "$3" ] ;;
    sha) [ -f "$1" ] && [ ! -L "$1" ] && [ "$(__hs "$1")" = "$3" ] ;;
    *) false ;;
  esac
}
__hmode() { stat -c %a -- "$1" 2>/dev/null || stat -f %Lp -- "$1" 2>/dev/null; }
__hfail() { echo "$__M"; printf 'E%s' "$1" | base64; echo "$__M"; echo "$__M"; exit 0; }
"""


def _expectation(expected: Expected) -> tuple[str, str]:
    if expected.get("absent"):
        return "absent", ""
    if "link" in expected:
        return "link", str(expected["link"])
    if "oversized" in expected:
        dev, ino, size, mtime = expected["oversized"]
        return "size", f"{dev} {ino} {size} {mtime // 1_000_000_000}"
    return "sha", str(expected["sha"])


def _apply(path: Path, request: PeerRequest, guard: Guard, run: Run) -> PeerReply:
    """`worker._apply`: publish new bytes (a staging file in the same folder, then a link for a new file or a rename
    over the old one, so a reader never sees half a file and a file made meanwhile is never overwritten), move, or
    delete, each only while the entry is still what the caller saw."""
    marker, q = f"__HERMES_{uuid.uuid4().hex}", shlex.quote(str(path))
    expected = request["expected"]
    kind, value = _expectation(expected)
    if str(path) != request["resolved"]:
        raise ValueError("File changed since patch validation.")
    lines = [f"__M={marker}", f"__f={q}", f"__hm \"$__f\" {kind} {shlex.quote(value)} || "
             "__hfail 'File changed since patch validation.'"]
    stdin = None
    destination = None
    if "data" in request:
        data = base64.b64decode(request["data"], validate=True)
        stdin = request["data"].encode("ascii")
        staging = shlex.quote(str(path.parent / f".hermes-{uuid.uuid4().hex}.tmp"))
        lines += [
            f"__d={shlex.quote(str(path.parent))}",
            '[ "$(__hr "$__d")" = "$__d" ] || __hfail "Folder changed since patch validation."',
            'mkdir -p -- "$__d" || __hfail "Could not create the folder."',
            "if printf eA== | base64 -d >/dev/null 2>&1; then __b=-d; else __b=-D; fi",
            f"__t={staging}",
            '(umask 077; set -C; base64 "$__b" > "$__t") || { rm -f -- "$__t"; __hfail "Could not stage the write."; }',
            '[ -f "$__f" ] && __m=$(__hmode "$__f") && chmod "$__m" "$__t"',
            f"__hm \"$__f\" {kind} {shlex.quote(value)} || "
            "{ rm -f -- \"$__t\"; __hfail 'File changed while writing. Read it again.'; }",
            ('ln -- "$__t" "$__f" ' if kind == "absent" else 'mv -f -- "$__t" "$__f" ') +
            '|| { rm -f -- "$__t"; __hfail "File changed while writing. Read it again."; }',
            'rm -f -- "$__t"',
            f'[ "$(__hs "$__f")" = {hashlib.sha256(data).hexdigest()} ] || '
            '__hfail "Post-write verification failed. Read the file again."',
            *_emit(marker, "printf O", '__hv "$__f"'),
        ]
    elif "destination" in request:
        destination = guard.path(request["destination"], write=True, entry=True)
        if str(destination) != request["resolved_destination"]:
            raise ValueError("Move destination changed since patch validation.")
        dest = shlex.quote(str(destination))
        lines += [
            f"__g={dest}",
            'mkdir -p -- "${__g%/*}" || __hfail "Could not create the folder."',
            '{ ln -P -- "$__f" "$__g" 2>/dev/null || ln -- "$__f" "$__g"; } || __hfail "The destination exists."',
            'rm -f -- "$__f" || { rm -f -- "$__g"; __hfail "Could not remove the moved file."; }',
            *_emit(marker, "printf O", '__hv "$__g"'),
        ]
    else:
        lines += ['rm -f -- "$__f" || __hfail "Could not delete the file."', *_emit(marker, "printf O", ":")]
    status, version = _sections(_run(run, _script(_MATCHES, *lines), stdin), marker)
    if status != b"O":
        raise ValueError(status[1:].decode("utf-8", "replace"))
    return {"success": True, "version": _version(version) if "data" in request or destination else None}


def _preview(path: Path, request: PeerRequest, guard: Guard, run: Run) -> PeerReply:
    """`worker`'s preview: a file of the workspace itself (no link on the way, no hard link, not under a Hermes
    home), whole up to *limit* or *length* bytes from *offset*."""
    root = guard.resolve(guard.cwd)
    named = root / _expanded(request["path"], guard.home)
    if (not root.name or path != named or root not in path.parents
            or any(home == path or home in path.parents for home in guard.homes)):
        raise PermissionError
    limit, offset, length = request["limit"], request.get("offset"), request.get("length", 0)
    marker, q = f"__HERMES_{uuid.uuid4().hex}", shlex.quote(str(path))
    if offset is None:
        read = f"head -c {limit + 1} -- \"$__f\""
    elif isinstance(offset, int) and isinstance(length, int) and 0 < length <= 1024 * 1024 and offset >= 0:
        read = f"tail -c +{offset + 1} -- \"$__f\" | head -c {length}"
    else:
        raise ValueError("Invalid file range.")
    lines = [
        f"__f={q}",
        'if [ -L "$__f" ]; then __k=L; elif [ ! -e "$__f" ]; then __k=A',
        'elif [ -f "$__f" ]; then __k=F; else __k=O; fi',
        'set -- $(__hv "$__f"); __size=${3:-0}',
        f'[ "$__k" = F ] && [ "$__size" -gt {limit} ] && __k=S',
        *_emit(marker, 'printf %s "$__k"', '__hv "$__f"',
               'stat -c %h -- "$__f" 2>/dev/null || stat -f %l -- "$__f"', f'[ "$__k" = F ] && {read}',
               '__hv "$__f"'),
    ]
    kind, before, links, data, after = _sections(_run(run, _script(*lines)), marker)
    match kind:
        case b"L":
            return {"link": ""}
        case b"A":
            return {"absent": True}
        case b"S":
            return {"oversized": _version(before)[:4]}
        case b"F":
            pass
        case _:
            raise ValueError("Expected a regular file.")
    version = _version(before)
    if links.strip() != b"1":
        raise PermissionError
    if offset is not None and not offset <= version[2]:
        raise ValueError("Invalid file range.")
    if (offset is None and len(data) > limit) or _version(after) != version:
        raise ValueError("File changed during read. Read it again.")
    result: PeerReply = {"data": base64.b64encode(data).decode("ascii")}
    if offset is not None:
        result["version"] = version
    return result


def _expanded(raw: str, home: Path) -> Path:
    return home if raw == "~" else home / raw[2:] if raw.startswith("~/") else Path(raw)


def _complete(path: Path, request: PeerRequest, guard: Guard, profile: str, run: Run) -> PeerReply:
    """`worker`'s completion: one listing of the directory the prefix names (links and anything but folders and
    regular files left out, the profiles folder never shown)."""
    exclude = Path(profile) / "profiles"
    planned = completion_plan(path, request["prefix"], request["kind"], exclude,
                              lambda raw: _expanded(raw, guard.home))
    if planned is None:
        return {"items": []}
    directory, shown, partial = planned
    marker = f"__HERMES_{uuid.uuid4().hex}"
    lines = [
        f"__d={shlex.quote(str(directory))}",
        "__hentries() { for __e in \"$__d\"/* \"$__d\"/.[!.]* \"$__d\"/..?*; do",
        '  if [ -L "$__e" ]; then continue; elif [ -d "$__e" ]; then printf "d%s\\0" "${__e##*/}"',
        '  elif [ -f "$__e" ]; then printf "f%s\\0" "${__e##*/}"; fi; done; }',
        *_emit(marker, '[ -d "$__d" ] && __hr "$__d"', "[ -d \"$__d\" ] && __hentries"),
    ]
    resolved, listed = _sections(_run(run, _script(*lines)), marker)
    if not resolved:
        raise FileNotFoundError(f"No such directory: {directory}")
    if request["kind"] and resolved.decode("utf-8", "surrogateescape").removesuffix("\n") != str(directory):
        return {"items": []}
    entries = ((row[1:], row[0] == "d") for row in listed.decode("utf-8", "surrogateescape").split("\0")[:-1]
               if row[1:].isprintable() and directory / row[1:] != exclude)
    return {"items": list(pick(entries, shown, partial, request["kind"], request["limit"]))}


# At most this much of a search's output comes back, so the whole answer (base64) fits in what the Desktop keeps of
# an exec's output, about 1 MiB (`main`'s device.py moves files in 512 KiB chunks for it). The rows a page needs are
# far fewer; a row cut at the bound is dropped and the answer says there is more.
_SEARCH_BYTES = 512 * 1024


def _search(path: Path, request: PeerRequest, guard: Guard, kind: str, run: Run) -> PeerReply:
    """`worker`'s search: ripgrep there with the caller's words when it is there, else `main`'s fallback (`find`
    pruning hidden folders, `grep -nHE` on what it finds: tools/file_operations_search.py `_search_with_grep_pruned`);
    rows whose file the guard protects are left out and counted."""
    if kind in ("m", "l"):
        raise FileNotFoundError(f"Path not found: {path}")
    marker, root, listing = f"__HERMES_{uuid.uuid4().hex}", shlex.quote(str(path)), request["listing"]
    words, query = request["words"], request["query"]
    hidden = f"\\( -name '.*' ! -path {root} \\) -prune"
    if listing and query["target"] == "files":
        fallback = f"find -H {root} {hidden} -o -type f -name {shlex.quote(query['glob'] or '*')} -print"
    else:
        if query["multiline"]:
            fallback = "echo 'Multiline search needs ripgrep (rg) in the terminal environment.' >&2; exit 2"
        else:
            pattern, flags = query["pattern"], ["-nHE"]
            if pattern.startswith("(?i)"):
                pattern, flags = pattern.removeprefix("(?i)"), [*flags, "-i"]
            flags += ["-C", str(query["context"])] if query["context"] > 0 else []
            flags += [{"files_only": "-l", "count": "-c"}[query["mode"]]] if query["mode"] in ("files_only", "count") \
                else []
            name = f" -name {shlex.quote(query['file_glob'])}" if query["file_glob"] else ""
            fallback = (f"find -H {root} {hidden} -o -type f{name} -exec grep {' '.join(flags)} "
                        f"-e {shlex.quote(pattern)} -- {{}} +")
    rg = f"rg --no-config --null {' '.join(shlex.quote(w) for w in words)} -- {root}"
    lines = [
        "__herr=$(mktemp 2>/dev/null || echo /tmp/hermes-search-$$)",
        "if command -v rg >/dev/null 2>&1; then __heng=rg; __hrun() { " + rg + "; }",
        "else __heng=grep; __hrun() { " + fallback + "; }; fi",
        # The rows a page needs, as `main` keeps them (`| head -n fetch_limit`); a listing is NUL-separated there.
        f'__hrun 2>"$__herr" | {"" if listing else f"head -n {int(request['fetch'])} | "}'
        f'head -c {_SEARCH_BYTES} > "$__herr.out"',
        *_emit(marker, 'printf %s "$__heng"', 'cat -- "$__herr.out"', 'head -c 1024 -- "$__herr"'),
        'rm -f -- "$__herr" "$__herr.out"',
    ]
    engine, out, err = _sections(_run(run, _script(*lines)), marker)
    cut = len(out) >= _SEARCH_BYTES
    if cut:   # the last row may be cut short
        out = out[:out.rfind(b"\0" if listing and engine == b"rg" else b"\n") + 1]
    text = out.decode("utf-8", "replace")
    rows: list[tuple[str, str]] = []   # (the file, the row as the caller reads it)
    if engine == b"rg":
        for row in (text.split("\0") if listing else text.split("\n")):
            name, _, rest = row.removesuffix("\n").partition("\0")
            if name and name != "--":   # --null puts NUL where a match row has `:` and a context row `-`
                rows.append((name, name + ((":" if _MATCHED.match(rest) else "-") + rest if rest else "")))
    else:
        for row in text.split("\n"):
            if not row or row == "--" or (query["mode"] == "count" and row.endswith(":0")):
                continue   # grep -c names the files without a match too; rg does not
            rows.append((row if listing else (m.group(2) if (m := _ROW.match(row)) else row), row))
    if not rows and err:
        raise ValueError(err.decode("utf-8", "replace").strip() or "Search failed")
    found: list[str] = []
    omitted = 0
    for name, row in rows:
        try:
            guard.check(Path(posixpath.normpath(name)), write=False)
        except PermissionError:
            omitted += 1
            continue
        found.append(row)
        if len(found) >= request["fetch"]:
            break
    return {"lines": found, "omitted": omitted, "cut": cut}


# A match row (`path:line:text`) or a context row (`path-line-text`) as rg and grep print them.
_ROW = re.compile(r"^((.*?)[:-](\d+)[:-])")
_MATCHED = re.compile(r"^\d+(?::|$)")   # a match row's line number, or a count


def respond(request: PeerRequest, run: Run) -> PeerReply:
    """`worker.respond` for *request*, through shell commands *run* there."""
    action = request["action"]
    ask: PeerRequest = {**request}
    if action == "apply":
        ask["guard"] = {**request["guard"], "approved": request.get("approved") or []}
    guard, kind, profile = _guard(ask, run)
    path = guard.path(request["path"], write=action in ("snapshot", "apply"), entry=request.get("entry", False))
    if action == "read":
        result = _read(path, request, kind, run)
    elif action == "snapshot":
        result = {**_snapshot(path, request["limit"], run), "review": guard.review}
    elif action == "apply":
        result = _apply(path, request, guard, run)
    elif action == "preview":
        result = _preview(path, request, guard, run)
    elif action == "complete":
        result = _complete(path, request, guard, profile, run)
    elif action == "search":
        result = _search(path, request, guard, kind, run)
    else:
        raise ValueError("Unknown file operation.")
    return {"path": str(path), **result}

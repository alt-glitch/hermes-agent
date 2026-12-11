"""Dangerous rules that read words wherever they stand, as `main` reads its text.

`main` matches most of its prompt rules anywhere in the command line, quoted prose included
(`git commit -m "rm -r x"` prompts). These checks keep that reach over the token stream of every
script the view holds, so the words of carried code (`sh -c`, `eval`, decoded pipes) count too.
"""

from __future__ import annotations

import re

from hermes.tools.approval.detect._rx import lazy
from hermes.tools.approval.detect import _paths as paths
from hermes.tools.approval.detect._match import (
    Hit,
    after,
    ends,
    has,
    in_streams,
    is_sep,
    nxt,
    pipe_after,
    redirect_targets,
    starts,
)
from hermes.tools.approval.detect._view import SEP_BG, SEP_LINE, SEP_PIPE, Stream, View

SHELL_NAMES = ("bash", "sh", "zsh", "ksh", "dash")
_RECURSIVE_FLAG = lazy(r"-[a-z]*r[a-z]*(?![a-z0-9_])|--recursive(?![a-z0-9_])", re.IGNORECASE)
_WRITABLE = lazy(r"(?:777|666|o\+[rwx]*w|a\+[rwx]*w)(?![a-z0-9_])")
_WRITABLE_ANY = lazy(r"777|666|o\+[rwx]*w|a\+[rwx]*w")
_DRIVE_SLASH = lazy(r"(?:[a-z]:)?/")


def _flags_then(st: Stream, i: int, test: object, dashes: str = "-") -> bool:
    """After token `i`: a run of option tokens, then a token passing `test`."""
    j = nxt(st, i)
    while j is not None:
        t = st.toks[j]
        if callable(test) and test(t):
            return True
        if not t.startswith(dashes):
            return False
        j = nxt(st, j)
    return False


def _later(st: Stream, i: int, test: object, stop: str = "seg") -> bool:
    return callable(test) and any(test(st.toks[j]) for j in after(st, i, stop))


def _next_is(st: Stream, i: int, test: object) -> bool:
    j = nxt(st, i)
    return j is not None and callable(test) and bool(test(st.toks[j]))


def rm_root_path(view: View) -> Hit | None:
    return in_streams(view, "rm", lambda st, i: ends(st.toks[i], "rm") and _flags_then(
        st, i, lambda t: bool(_DRIVE_SLASH.match(t.lower()))))


def rm_recursive(view: View) -> Hit | None:
    return in_streams(view, "rm", lambda st, i: ends(st.toks[i], "rm") and _next_is(
        st, i, lambda t: t.startswith("-") and "r" in t[1:].lower()))


def rm_recursive_long(view: View) -> Hit | None:
    return in_streams(view, "rm", lambda st, i: ends(st.toks[i], "rm") and _next_is(
        st, i, lambda t: starts(t, "--recursive")))


def rm_recursive_late(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        if not ends(st.toks[i], "rm"):
            return False
        first = True
        for j in after(st, i):
            t = st.toks[j]
            if t == "--":
                return False
            if not first and _RECURSIVE_FLAG.fullmatch(t):
                return True
            if st.quoted[j] or any(c in t for c in "\"';|&"):
                return False
            first = False
        return False

    return in_streams(view, "rm", test)


def chmod_writable(view: View) -> Hit | None:
    return in_streams(view, "chmod", lambda st, i: ends(st.toks[i], "chmod") and _flags_then(
        st, i, lambda t: bool(_WRITABLE.match(t))))


def chmod_writable_long(view: View) -> Hit | None:
    return in_streams(view, "chmod", lambda st, i: ends(st.toks[i], "chmod") and _next_is(
        st, i, lambda t: starts(t, "--recursive")) and _later(st, i, lambda t: bool(_WRITABLE_ANY.search(t)), "all"))


def chown_root(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        j = nxt(st, i)
        if not ends(st.toks[i], "chown") or j is None or not re.fullmatch(r"(?:-\S*)?r", st.toks[j], re.IGNORECASE):
            return False
        k = nxt(st, j)
        return k is not None and st.toks[k].startswith("root")

    return in_streams(view, "chown", test)


def chown_root_long(view: View) -> Hit | None:
    return in_streams(view, "chown", lambda st, i: ends(st.toks[i], "chown") and _next_is(
        st, i, lambda t: bool(re.match(r"--recur[a-z]*(?![a-z0-9_])", t))) and _later(
        st, i, lambda t: "root" in t, "all"))


def block_device_write(view: View) -> Hit | None:
    return _redirect(view, lambda p: p.startswith("/dev/sd"))


def _redirect(view: View, test: object, ops: str = "") -> Hit | None:
    for st in view.streams:
        if st.inert:
            continue
        for j, target in redirect_targets(st):
            if ops and st.toks[j].rstrip("0123456789").lstrip("0123456789&") not in ops.split():
                continue
            if callable(test) and test(target.lower()):
                return (st.tier, " ".join(st.toks[max(0, j - 3):j + 2]))
    return None


def system_config_redirect(view: View) -> Hit | None:
    return _redirect(view, paths.system_config)


def sensitive_redirect(view: View) -> Hit | None:
    return _redirect(view, paths.sensitive_target, ops="> >> &> &>>")


def project_redirect(view: View) -> Hit | None:
    return _redirect(view, lambda p: paths.project_env(_trim(p)) or paths.project_config(_trim(p)),
                     ops="> >> &> &>>")


def store_redirect(view: View) -> Hit | None:
    return _redirect(view, lambda p: paths.hermes_store_root(_trim(p)))


def _trim(p: str) -> str:
    return re.split(r"[\s;&|<>\"'`()]", p, maxsplit=1)[0]


def sql_drop(view: View) -> Hit | None:
    return in_streams(view, "drop", lambda st, i: ends(st.toks[i], "drop") and _next_is(
        st, i, lambda t: starts(t, "table") or starts(t, "database")))


def sql_truncate(view: View) -> Hit | None:
    return in_streams(view, "truncate", lambda st, i: ends(st.toks[i], "truncate") and _next_is(
        st, i, lambda t: bool(re.match(r"\w", t))))


def sql_delete(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        j = nxt(st, i)
        if not ends(st.toks[i], "delete") or j is None or not starts(st.toks[j], "from"):
            return False
        word_quoted = st.quoted[j]
        for k in range(j + 1, len(st.toks)):
            t = st.toks[k]
            if is_sep(t) or st.quoted[k] != word_quoted or re.search(r"[;&|#<>'\"`]|--|/\*|\$(?!\w*$)", t):
                return True
            if has(t, "where"):
                return False
            if st.ends[k] and word_quoted:
                return True
        return True

    return in_streams(view, "delete", test)


def systemctl_stop(view: View) -> Hit | None:
    return in_streams(view, "systemctl", lambda st, i: ends(st.toks[i], "systemctl") and _flags_then(
        st, i, lambda t: any(starts(t, v) for v in ("stop", "restart", "disable", "mask"))))


def kill_9_all(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        j = nxt(st, i)
        return ends(st.toks[i], "kill") and j is not None and st.toks[j] == "-9" and _next_is(
            st, j, lambda t: re.match(r"-1(?![a-z0-9_])", t) is not None)

    return in_streams(view, "kill", test)


def pkill_9(view: View) -> Hit | None:
    return in_streams(view, "pkill", lambda st, i: ends(st.toks[i], "pkill") and _next_is(
        st, i, lambda t: re.match(r"-9(?![a-z0-9_])", t) is not None))


def _killall_flags(st: Stream, i: int) -> list[str]:
    out: list[str] = []
    j = nxt(st, i)
    while j is not None and st.toks[j].startswith("-"):
        out.append(st.toks[j])
        j = nxt(st, j)
    if j is not None:
        out.append(st.toks[j])
    return out


def killall_kill(view: View) -> Hit | None:
    return in_streams(view, "killall", lambda st, i: ends(st.toks[i], "killall") and any(
        re.match(r"-(?:9|kill|sigkill)(?![a-z0-9_])", t, re.IGNORECASE) for t in _killall_flags(st, i)))


def killall_signal(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        flags = _killall_flags(st, i)
        return ends(st.toks[i], "killall") and any(
            f == "-s" and k + 1 < len(flags) and re.match(r"(?:kill|sigkill|9)(?![a-z0-9_])", flags[k + 1],
                                                         re.IGNORECASE) is not None
            for k, f in enumerate(flags))

    return in_streams(view, "killall", test)


def killall_regex(view: View) -> Hit | None:
    return in_streams(view, "killall", lambda st, i: ends(st.toks[i], "killall") and any(
        re.match(r"-r(?![a-z0-9_])", t, re.IGNORECASE) for t in _killall_flags(st, i) if t.startswith("-")))


def metadata_endpoint(view: View) -> Hit | None:
    pattern = re.compile(r"(?<![\d.])(?:169\.254\.169\.254|100\.100\.100\.200)(?![\d.])"
                         r"|(?<![\w.-])metadata\.google\.internal(?![\w.-])|fd00:ec2::254")
    for anchor in ("169", "100", "metadata", "fd00"):
        hit = in_streams(view, anchor, lambda st, i: pattern.search(st.toks[i].lower()) is not None)
        if hit is not None:
            return hit
    return None


def _shell_after_pipe(st: Stream, j: int, names: tuple[str, ...] = SHELL_NAMES) -> bool:
    k = pipe_after(st, j)
    return k is not None and any(starts(st.toks[k], n) for n in names)


def decode_to_shell(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        if not any(ends(st.toks[i], n) for n in ("base64", "base32", "base16")):
            return False
        if not _next_is(st, i, lambda t: t in ("-d", "-D") or starts(t, "--decode") or re.match(r"-[dD]\b", t)):
            return False
        return any(_shell_after_pipe(st, j) for j in range(i + 1, len(st.toks)))

    return next((h for a in ("base64", "base32", "base16") if (h := in_streams(view, a, test))), None)


def xxd_to_shell(view: View) -> Hit | None:
    return in_streams(view, "xxd", lambda st, i: ends(st.toks[i], "xxd") and _next_is(
        st, i, lambda t: starts(t, "-r")) and any(_shell_after_pipe(st, j) for j in range(i + 1, len(st.toks))))


def tr_to_shell(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        if not has(st.toks[i], "echo"):
            return False
        pipes = [j for j in range(i + 1, len(st.toks)) if pipe_after(st, j) is not None]
        if len(pipes) < 2:
            return False
        a, b = pipes[0], pipes[1]
        return starts(st.toks[a + 1], "tr") and _shell_after_pipe(st, b)

    return in_streams(view, "echo", test)


def openssl_to_shell(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        if not has(st.toks[i], "openssl"):
            return False
        toks = st.toks
        for j in range(i + 1, len(toks)):
            if has(toks[j], "base64") or has(toks[j], "enc"):
                for k in range(j + 1, len(toks)):
                    if pipe_after(st, k) is not None:
                        break
                    if re.fullmatch(r"-[dD]", toks[k]):
                        return any(_shell_after_pipe(st, m) for m in range(k + 1, len(toks)))
        return False

    return in_streams(view, "openssl", test)


def _glued(tok: str, name: str) -> str:
    """What follows `name` inside its own token (`main` reads `tee/etc/x` as tee and a target)."""
    t = tok.lower()
    k = t.find(name)
    while k >= 0 and not has(t[k:k + len(name)] + " ", name):
        k = t.find(name, k + 1)
    return t[k + len(name):] if k >= 0 and has(t, name) else ""


def tee_sensitive(view: View) -> Hit | None:
    def target(t: str) -> bool:
        return _contains(t, paths.sensitive_target)

    return in_streams(view, "tee", lambda st, i: has(st.toks[i], "tee") and (
        target(_glued(st.toks[i], "tee")) or _later(st, i, target, "all")))


def tee_project(view: View) -> Hit | None:
    def target(t: str) -> bool:
        return re.search(r"(?:\.env(?:\.[^/\s\"'`]+)?|config\.yaml)$", _trim(t.strip("\"'"))) is not None

    return in_streams(view, "tee", lambda st, i: has(st.toks[i], "tee") and (
        target(_glued(st.toks[i], "tee")) or _later(st, i, target, "all")))


def _contains(tok: str, test: object) -> bool:
    """Whether some suffix of the token starting at `/` or `~` is a path `test` accepts."""
    t = tok.lower().strip("\"'")
    return callable(test) and any(test(t[k:]) for k in range(len(t)) if t[k] in "/~")


def xargs_rm(view: View) -> Hit | None:
    return in_streams(view, "xargs", lambda st, i: ends(st.toks[i], "xargs") and nxt(st, i) is not None and _later(
        st, i, lambda t: has(t, "rm"), "all"))


def find_exec_rm(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        if not has(st.toks[i], "find"):
            return False
        for j in (i, *after(st, i, "all")):
            t = st.toks[j]
            if (t.endswith("-exec") or t.endswith("-execdir")) and _next_is(
                    st, j, lambda u: re.match(r"(?:/\S*/)?rm(?![a-z0-9_])", u.lower()) is not None):
                return True
        return False

    return in_streams(view, "find", test)


def find_delete(view: View) -> Hit | None:
    def delete(t: str) -> bool:
        return re.search(r"-delete(?![a-z0-9_])", t) is not None

    return in_streams(view, "find", lambda st, i: has(st.toks[i], "find") and (
        delete(_glued(st.toks[i], "find")) or _later(st, i, delete, "all")))


def pipe_tokens(st: Stream, j: int) -> int | None:
    return pipe_after(st, j)


def background_end(st: Stream, j: int) -> bool:
    rest = [t for t in st.toks[j + 1:] if t != SEP_LINE]
    return not rest or rest[0] == "\x00;"


__all__ = ["SEP_BG", "SEP_PIPE"]

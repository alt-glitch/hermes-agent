"""Prompt rules about particular tools: fetch-and-run, reverse shells, credential uploads, Hermes'
own lifecycle and stores, containers, git, sudo and package managers."""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Sequence

from hermes.tools.approval.detect import _paths as paths
from hermes.tools.approval.detect._lex import Cmd, Script
from hermes.tools.approval.detect._match import (
    Hit,
    ahead,
    ends,
    first,
    has,
    in_cmds,
    in_execs,
    in_streams,
    is_sep,
    later,
    nxt,
    operands,
    pipe_after,
    starts,
    tok,
)
from hermes.tools.approval.detect._rx import lazy
from hermes.tools.approval.detect._view import SEP_BG, SEP_LINE, SEP_PIPE, SHELLS, Exec, Stream, View

_FETCH = ("curl", "wget")
_SINK_SHELLS = ("bash", "sh", "zsh", "ksh", "dash", "fish", "csh", "tcsh", "ash")
_INTERPRETER_RE = lazy(r"(?:python[0-9.]*|node|perl|ruby|php)(?:\.exe)?")
_SINK_LAUNCHERS = frozenset({"sudo", "doas", "env", "exec", "nohup", "setsid", "time", "command", "nice", "timeout",
                             "stdbuf", "ionice", "busybox", "toybox", "xargs", "unbuffer", "chrt", "taskset"})
_SECRET_VAR = r"\$\{?\w*(?:key|token|secret|passwd|password|credential)\w*\}?"
_SECRET_FILE = (r"~/\.ssh(?:/|$|(?=[^\w-]))|~/\.hermes/(?:profiles/[^/\s]+/)?(?:\.op)?\.env(?![a-z0-9_])"
                r"|~/\.(?:netrc|pgpass|npmrc|pypirc)(?![a-z0-9_])|\.env(?:\.[^/\s\"'`]+)?(?![\w-])"
                r"|~/\.(?:aws/credentials|git-credentials|config/gh/hosts\.yml|docker/config\.json|kube/config)"
                r"(?![a-z0-9_])|/etc/(?:shadow|passwd)(?![a-z0-9_])|(?<![a-z0-9_])id_(?:rsa|ed25519|ecdsa|dsa)(?![a-z0-9_])")
_SECRET_RE = lazy(_SECRET_VAR + "|" + _SECRET_FILE, re.IGNORECASE)
_SECRET_FILE_RE = lazy(_SECRET_FILE, re.IGNORECASE)
_UPLOAD_SHORT = lazy(r"-[a-zA-Z]*[dFT]")
_UPLOAD_LONG = lazy(r"--(?:data(?:-binary|-raw|-urlencode|-ascii)?|form(?:-string)?|upload-file|json"
                          r"|post-(?:data|file)|body-(?:data|file))(?:=|$)")
_GIT_VALUED = frozenset({"-c", "-C", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix",
                         "--config-env", "--attr-source"})


def _is_sink(ex: Exec) -> bool:
    """A shell or script interpreter that would run what it reads on stdin."""
    if ex.is_(*_SINK_SHELLS, *(s + ".exe" for s in _SINK_SHELLS)):
        return True
    if any(_INTERPRETER_RE.fullmatch(n) for n in ex.names):
        rest = [v for v in ex.args if not v.startswith("-") or v == "-"]
        return not rest or rest[0] == "-"
    return False


def _upstream_fetch(ex: Exec, memo: dict[int, bool]) -> bool:
    """Some command earlier in the pipeline mentions curl or wget (memoized along the pipeline)."""
    chain: list[Cmd] = []
    cmd = ex.cmd.prev
    while cmd is not None and id(cmd) not in memo:
        chain.append(cmd)
        cmd = cmd.prev
    found = memo.get(id(cmd), False) if cmd is not None else False
    for c in reversed(chain):
        found = found or any(has(w.value, f) for w in c.words for f in _FETCH)
        memo[id(c)] = found
    return found


def curl_to_shell(view: View) -> Hit | None:
    piped: Hit | None = None
    memo: dict[int, bool] = {}
    for ex in view.execs:
        if not ex.inert and ex.cmd.prev is not None and _is_sink(ex) and _upstream_fetch(ex, memo):
            piped = first(piped, (ex.tier, ex.cmd.text))
    text = (in_streams(view, f, lambda st, i: (has(st.toks[i], "curl") or has(st.toks[i], "wget")) and later(
        st, i, _pipes_to_sink, "all")) for f in _FETCH)
    return first(piped, *text)


def _pipes_to_sink(st: Stream, j: int) -> bool:
    """Token `j` pipes into a shell or a script interpreter reading stdin (`main`'s text read)."""
    toks, t = st.toks, st.toks[j]
    if t == SEP_PIPE or t in ("|", "|&") or (t.endswith("|") and not t.endswith("||")):
        k = j + 1
        while k < len(toks) and not is_sep(toks[k]) and _skippable(toks[k]):
            k += 1
        return k < len(toks) and not is_sep(toks[k]) and _sink_word(toks[k], k + 1 < len(toks) and toks[k + 1])
    if "|" in t and not t.startswith("||") and not is_sep(t):
        rest = t.rsplit("|", 1)[1]
        return bool(rest) and re.fullmatch(r"(?:[/\w]*/)?(?:bash|sh|zsh|ksh|dash)(?:-c.*)?", rest) is not None
    return t.startswith(">(") and _sink_word(t[2:].lstrip("({"), False)


def _skippable(tok: str) -> bool:
    base = tok.lstrip("({").rsplit("/", 1)[-1]
    return base in _SINK_LAUNCHERS or tok.startswith("-") or re.fullmatch(r"\w+=\S*|\d+[smhd]?", tok) is not None \
        or tok in ("(", "{")


def _sink_word(tok: str, following: str | bool) -> bool:
    base = tok.lstrip("({\"'").rstrip("\"');&").replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
    if base in _SINK_SHELLS:
        return True
    if _INTERPRETER_RE.fullmatch(base):
        return not following or not isinstance(following, str) or following == "-" or is_sep(following)
    return False


def proc_shell(view: View) -> Hit | None:
    def test(ex: Exec) -> bool:
        words = [*ex.argv[1:], *(r.target for r in ex.cmd.redirs if r.op == "<")]
        return any(_fetch_script(p) for w in words for p in w.procs)

    return first(in_execs(view, _SINK_SHELLS[:5], test), _text_proc(view, _SINK_SHELLS[:5]))


def proc_source(view: View) -> Hit | None:
    return first(in_execs(view, ("source", "."), lambda ex: any(_fetch_script(p) for w in ex.argv[1:2]
                                                                 for p in w.procs)), _text_proc(view, ("source",)))


def _fetch_script(script: object) -> bool:
    cmds = getattr(script, "cmds", [])
    return bool(cmds) and bool(cmds[0].words) and cmds[0].words[0].value.rsplit("/", 1)[-1] in _FETCH


def _text_proc(view: View, names: tuple[str, ...]) -> Hit | None:
    rx = re.compile(r"<\s*<?\s*\(\s*(?:curl|wget)(?![a-z0-9_])")

    def test(st: Stream, i: int) -> bool:
        t = st.toks[i]
        if not any(ends(t, n) for n in names) or (len(t) > 2 and t[-len(names[0]) - 1:-len(names[0])] in ".-"):
            return False
        return rx.match("".join(st.toks[i + 1:i + 4])) is not None

    return next((h for n in names if (h := in_streams(view, n, test))), None)


def eval_fetch(view: View) -> Hit | None:
    def test(ex: Exec) -> bool:
        return any(_fetch_script(s) for w in ex.argv[1:] for s in w.subs)

    pre = re.compile(r"(?:(?<![a-z0-9_])eval|(?<![a-z0-9_])source|\.)\s*[\"']?(?:\$\(\s*|`\s*)$")
    text_hit: Hit | None = None
    for script in view.scripts:
        low = script.source.lower()
        for f in _FETCH:
            k = low.find(f)
            while k >= 0 and text_hit is None:
                if pre.search(low[max(0, k - 32):k]) and (k + len(f) == len(low) or not low[k + len(f)].isalnum()):
                    text_hit = (0, script.source)
                k = low.find(f, k + 1)
    return first(in_execs(view, ("eval", "source", "."), test), text_hit)


def download_run(view: View) -> Hit | None:
    targets: dict[str, int] = {}
    for n, ex in enumerate(view.execs):
        if ex.inert:
            continue
        if ex.is_(*_FETCH, "curl.exe", "wget.exe"):
            for t in _download_targets(ex):
                targets.setdefault(t, n)
            continue
        if targets and _runs_target(ex, targets, n):
            return (ex.tier, ex.cmd.text)
    return None


def _download_targets(ex: Exec) -> list[str]:
    out: list[str] = []
    args = ex.args
    remote = False
    for k, v in enumerate(args):
        if v in ("-o", "-O", "--output", "--output-document") or re.fullmatch(r"-[a-zA-Z]*o", v):
            if k + 1 < len(args):
                out.append(args[k + 1])
            remote = remote or v == "-O"
        elif v.startswith(("--output=", "--output-document=")):
            out.append(v.split("=", 1)[1])
        elif re.fullmatch(r"-[a-zA-Z]*o\S+", v):
            out.append(v[v.index("o") + 1:])
        elif v in ("--remote-name", "--remote-name-all") or re.fullmatch(r"-[a-zA-Z]*O[a-zA-Z]*", v):
            remote = True
    if remote or ex.is_("wget", "wget.exe"):
        out.extend(u.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1] for u in args if "://" in u)
    out.extend(r.target.value for r in ex.cmd.redirs if r.op in (">", ">>", ">|"))
    return [t.rsplit("/", 1)[-1] for t in out if t]


# Options that only check a script's syntax (perl -c runs BEGIN blocks, so it is not one).
_CHECK_ONLY = {"sh": r"-[vx]*n[nvx]*", "node": r"--check|-c", "ruby": r"-w?c|-cw", "php": r"-l"}


def _checks_only(ex: Exec) -> bool:
    fam = next((f for f in _CHECK_ONLY if ex.is_(f, *(SHELLS if f == "sh" else ()))), None)
    flags = [v for v in ex.args if v.startswith("-")]
    return fam is not None and bool(flags) and all(re.fullmatch(_CHECK_ONLY[fam], v) for v in flags)


def _runs_target(ex: Exec, targets: dict[str, int], n: int) -> bool:
    def known(v: str) -> bool:
        return targets.get(v.replace("\\", "/").rsplit("/", 1)[-1], n) < n

    def cat_of_target(s: Script) -> bool:
        return bool(s.cmds) and len(s.cmds[0].words) > 1 and s.cmds[0].words[0].value == "cat" and known(
            s.cmds[0].words[1].value)

    if "/" in ex.argv[0].value and known(ex.argv[0].value):
        return True
    runner = ex.is_(*SHELLS, "source", ".", "eval", "python", "python3", "perl", "ruby", "node", "php", "pwsh",
                    "powershell")
    if runner and not _checks_only(ex):
        rest = [v for v in ex.args if not v.startswith("-")]
        if (rest and known(rest[0])) or any(r.op == "<" and known(r.target.value) for r in ex.cmd.redirs):
            return True
        if any(cat_of_target(p) for w in ex.argv[1:] for p in (*w.subs, *w.procs)):
            return True
    if ex.cmd.prev is not None and _is_sink(ex):
        prev = ex.cmd.prev
        if prev.words and prev.words[0].value == "cat" and any(known(w.value) for w in prev.words[1:]):
            return True
    return any(cat_of_target(s) for s in ex.argv[0].subs)


def dev_tcp(view: View) -> Hit | None:
    return in_cmds(view, lambda cmd: any(
        re.match(r"/dev/(?:tcp|udp)/", r.target.value.lower()) for r in cmd.redirs if r.heredoc is None))


def netcat_exec(view: View) -> Hit | None:
    rx = re.compile(r"-[a-zA-Z]*[ec](?![A-Za-z0-9_])|--(?:sh-)?exec(?![a-z0-9_])")
    best: Hit | None = None
    for ex in view.execs:
        if not ex.inert and any(re.fullmatch(r"(?:nc|ncat|netcat)(?:\.\w+)?", n) for n in ex.names) and any(
                rx.match(v) for v in ex.args) and (best is None or ex.tier < best[0]):
            best = (ex.tier, ex.cmd.text)
    return best


def socat_exec(view: View) -> Hit | None:
    rx = re.compile(r"(?<![a-z0-9_])(?:exec|system):", re.IGNORECASE)
    best: Hit | None = None
    for ex in view.execs:
        if not ex.inert and any(re.fullmatch(r"socat(?:\.\w+)?", n) for n in ex.names) and any(
                rx.search(v) for v in ex.args) and (best is None or ex.tier < best[0]):
            best = (ex.tier, ex.cmd.text)
    return best


def credential_upload(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        t = st.toks[i]
        return any(ends(t, n) for n in ("curl", "wget", "curl.exe", "wget.exe")) and later(st, i, _upload_value)

    best = next((h for f in ("curl", "wget") if (h := in_streams(view, f, test))), None)
    for ex in view.execs:
        if not ex.inert and (ex.dynamic or _glob_fetch(ex)) and any(
                _upload_value_args(ex.args, k) for k in range(len(ex.args))):
            best = first(best, (ex.tier, ex.cmd.text))
    return best


def _glob_fetch(ex: Exec) -> bool:
    """`/usr/bin/cur[l]`, `wge*`: a glob the shell may expand to curl or wget."""
    return any(c in n for n in ex.names for c in "*?[") and any(
        fnmatch.fnmatchcase(tool, n) for n in ex.names for tool in ("curl", "wget", "curl.exe", "wget.exe"))


def _upload_value(st: Stream, j: int) -> bool:
    args = [st.toks[k] for k in range(j, min(j + 2, len(st.toks))) if not is_sep(st.toks[k])]
    return _upload_value_args(args, 0)


def _upload_value_args(args: Sequence[str], k: int) -> bool:
    v = args[k]
    if _UPLOAD_SHORT.match(v):
        m = _UPLOAD_SHORT.match(v)
        rest = v[m.end():] if m else ""
    elif _UPLOAD_LONG.match(v):
        rest = v.split("=", 1)[1] if "=" in v else ""
    else:
        return False
    value = rest or (args[k + 1] if k + 1 < len(args) else "")
    return bool(value) and _SECRET_RE.search(value.lower()) is not None


def credential_pipe(view: View) -> Hit | None:
    """A credential file in one pipeline stage, then curl/wget with an upload flag in the next."""
    def separator(st: Stream, j: int) -> bool:
        return is_sep(st.toks[j])

    def fetch(st: Stream, j: int) -> bool:
        return has(st.toks[j], "curl") or has(st.toks[j], "wget")

    def upload(st: Stream, j: int) -> bool:
        return bool(_UPLOAD_SHORT.fullmatch(st.toks[j]) or _UPLOAD_LONG.match(st.toks[j]))

    for st in view.streams:
        for i, t in enumerate(st.toks):
            if st.inert or is_sep(t) or not _SECRET_FILE_RE.search(t.lower()):
                continue
            pipe = ahead(st, i, separator, "all")
            f = ahead(st, pipe, fetch) if pipe is not None and st.toks[pipe] == SEP_PIPE else None
            if f is not None and later(st, f - 1, upload):
                return (st.tier, " ".join(st.toks[i:i + 8]))
    return None


def heredoc_shell(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        t = st.toks[i]
        return any(ends(t, s) for s in _SINK_SHELLS[:5]) and nxt(st, i) is not None and st.toks[i + 1].startswith(
            "<<")

    return next((h for s in _SINK_SHELLS[:5] if (h := in_streams(view, s, test))), None)


def chmod_run(view: View) -> Hit | None:
    def runs_dot(st: Stream, j: int) -> bool:
        t, toks = st.toks[j], st.toks
        follows = j + 1 < len(toks) and toks[j + 1].startswith("./")
        return (is_sep(t) and t != SEP_LINE and follows) or bool(re.search(r"[;&|]+\s*\./", t)) or (
            bool(t) and t[-1] in ";&|" and follows)

    return in_streams(view, "chmod", lambda st, i: ends(st.toks[i], "chmod") and nxt(st, i) is not None and starts(
        st.toks[i + 1], "+x") and later(st, i + 1, runs_dot, "all"))


def sudo_flag(view: View) -> Hit | None:
    rx = re.compile(r"(?:-s|-a)(?![a-z0-9_])|--st[a-z]*(?![a-z0-9_])|--a[a-z]*(?![a-z0-9_])", re.IGNORECASE)
    flag = tok(rx.match)
    return in_streams(view, "sudo", lambda st, i: has(st.toks[i], "sudo") and later(st, i, flag))


def sudo_combined(view: View) -> Hit | None:
    flag = tok(re.compile(r"-[a-z]*[sa][a-z]*(?![a-z0-9_])", re.IGNORECASE).match)
    return in_streams(view, "sudo", lambda st, i: has(st.toks[i], "sudo") and later(st, i, flag))


def _pkg(view: View, names: tuple[str, ...], subs: frozenset[str], yarn: bool = False) -> Hit | None:
    def test(ex: Exec) -> bool:
        prev_dash = False
        for v in ex.args:
            low = v.lower()
            if low in subs or (yarn and low == "global" and not prev_dash):
                if low in subs:
                    return True
                continue
            if v.startswith("-"):
                prev_dash = True
                continue
            if not prev_dash:
                return False
            prev_dash = False
        return False

    return in_execs(view, names, test)


def npm_uninstall(view: View) -> Hit | None:
    return _pkg(view, ("npm",), frozenset({"uninstall", "unlink", "remove", "rm", "r", "un"}))


def pnpm_uninstall(view: View) -> Hit | None:
    return _pkg(view, ("pnpm",), frozenset({"uninstall", "remove", "rm", "un"}))


def yarn_uninstall(view: View) -> Hit | None:
    return _pkg(view, ("yarn",), frozenset({"uninstall", "remove"}), yarn=True)


def pip_uninstall(view: View) -> Hit | None:
    return _pkg(view, ("pip", "pip3"), frozenset({"uninstall"}))


def brew_uninstall(view: View) -> Hit | None:
    return _pkg(view, ("brew",), frozenset({"uninstall", "remove", "rm"}))


def dd_copy(view: View) -> Hit | None:
    return in_execs(view, ("dd",), lambda ex: any("if=" in v.lower() for v in ex.args))


def mkfs_any(view: View) -> Hit | None:
    best: Hit | None = None
    for ex in view.execs:
        if not ex.inert and any(re.match(r"mkfs(?![a-z0-9_])", n) for n in ex.names) and (
                best is None or ex.tier < best[0]):
            best = (ex.tier, ex.cmd.text)
    return best


def find_dynamic(view: View) -> Hit | None:
    rx = re.compile(r"-(?:\{[^}\s]*(?:delete|exec(?:dir)?)[^}\s]*\}|(?:del(?:ete?)?|exec(?:dir)?)[*?\[])")
    return in_execs(view, ("find",), lambda ex: any(
        not any(q in w.raw for q in "'\"\\") and rx.match(w.raw) for w in ex.argv[1:]))


def tool_dynamic(view: View) -> Hit | None:
    rx = re.compile(r"--(?:pre|hostname-bin|compress-program|pager|html)(?:\{|[*?\[])")
    return in_execs(view, ("rg", "sort", "ag", "man"), lambda ex: any(
        not any(q in w.raw for q in "'\"\\") and rx.match(w.raw) for w in ex.argv[1:]))


def ln_sensitive(view: View) -> Hit | None:
    return in_execs(view, ("ln",), lambda ex: bool(operands(ex)) and paths.home_create_target(
        operands(ex)[-1].value.lower()))


def touch_sensitive(view: View) -> Hit | None:
    def test(ex: Exec) -> bool:
        args = ex.argv[1:]
        for k, w in enumerate(args):
            if k > 0 and args[k - 1].value in ("-r", "--reference") and (k < 2 or args[k - 2].value != "--"):
                continue
            if paths.home_create_target(w.value.lower()):
                return True
        return False

    return in_execs(view, ("touch", "mkdir"), test)


__all__ = ["SEP_BG", "pipe_after"]

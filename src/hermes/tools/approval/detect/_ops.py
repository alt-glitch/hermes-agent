"""Prompt rules for Hermes' own lifecycle and files, containers, git and file copies or edits."""

from __future__ import annotations

import re
from collections.abc import Callable
from itertools import islice

from hermes.tools.approval.detect import _paths as paths
from hermes.tools.approval.detect._match import Hit, after, ends, first, has, in_execs, in_streams, is_sep, nxt, starts
from hermes.tools.approval.detect._view import SEP_BG, SEP_LINE, Exec, Stream, View

_GIT_VALUED = frozenset({"-c", "-C", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix",
                         "--config-env", "--attr-source"})
_GIT_NO_VALUE = frozenset({"--no-pager", "--paginate", "--bare", "--no-replace-objects", "--no-lazy-fetch",
                           "--no-optional-locks", "--no-advice", "--literal-pathspecs", "--glob-pathspecs",
                           "--noglob-pathspecs", "--icase-pathspecs", "--html-path", "--man-path", "--info-path",
                           "--version", "--help", "-p", "-P", "-v", "-h"})
_GATED = frozenset({"push", "reset", "clean", "branch"})
_HERMES_VALUED = frozenset({"--profile", "-p", "--config", "--model", "-m", "--provider", "--reasoning",
                            "--toolsets", "-t", "--resume", "-r", "--skills", "-s", "--oneshot", "-z", "--usage-file",
                            "--in", "--cpu-profile"})


def _flag_run(st: Stream, i: int) -> list[int]:
    """Indexes after `i` of `main`'s global-flag run: each flag may take one non-flag value."""
    out: list[int] = []
    j = nxt(st, i)
    while j is not None:
        out.append(j)
        if not st.toks[j].startswith("-"):
            return out
        j = nxt(st, j)
    return out


def _after_flags(st: Stream, i: int, test: object) -> bool:
    """Some token reachable past a global-flag run passes `test(stream, index)`."""
    run = _flag_run(st, i)
    for k, j in enumerate(run):
        prev_flag = k > 0 and st.toks[run[k - 1]].startswith("-")
        if (k == 0 or prev_flag or st.toks[run[k - 1]].startswith("-")) and callable(test) and test(st, j):
            return True
        if not st.toks[j].startswith("-") and not prev_flag:
            return False
    return False


def _word_is(st: Stream, j: int, *names: str) -> bool:
    return any(starts(st.toks[j], n) for n in names)


def _then(st: Stream, j: int, *names: str) -> bool:
    k = nxt(st, j)
    return k is not None and _word_is(st, k, *names)


def gateway_stop(view: View) -> Hit | None:
    return in_streams(view, "hermes", lambda st, i: ends(st.toks[i], "hermes") and _after_flags(
        st, i, lambda s, j: s.toks[j] == "gateway" and _then(s, j, "stop", "restart")))


def hermes_update(view: View) -> Hit | None:
    return in_streams(view, "hermes", lambda st, i: ends(st.toks[i], "hermes") and _then(st, i, "update"))


def _docker(view: View, names: tuple[str, ...], test: object) -> Hit | None:
    def anchored(st: Stream, i: int) -> bool:
        return any(ends(st.toks[i], n) for n in names) and _after_flags(st, i, test)

    return next((h for n in names if (h := in_streams(view, n.split("-")[0], anchored))), None)


def _valued(st: Stream, j: int, *flags: str) -> bool:
    t = st.toks[j].lower()
    for f in flags:
        if t.startswith(f + "=") and len(t) > len(f) + 1:
            return True
        if t == f and nxt(st, j) is not None:
            return True
    return False


def docker_host(view: View) -> Hit | None:
    return _docker(view, ("docker",), lambda st, j: _valued(st, j, "-h", "--host"))


def docker_context(view: View) -> Hit | None:
    return _docker(view, ("docker",), lambda st, j: _valued(st, j, "-c", "--context"))


def docker_context_use(view: View) -> Hit | None:
    return in_streams(view, "docker", lambda st, i: ends(st.toks[i], "docker") and _then(st, i, "context") and _then(
        st, i + 1, "use"))


def podman_remote(view: View) -> Hit | None:
    return _docker(view, ("podman",), lambda st, j: _valued(st, j, "--url", "--connection", "--identity"))


def podman_remote_mode(view: View) -> Hit | None:
    return _docker(view, ("podman",), lambda st, j: _word_is(st, j, "-r", "--remote"))


def docker_env(view: View) -> Hit | None:
    rx = re.compile(r"(?<![a-z0-9_])(?:docker_host|docker_context|container_host|container_connection)=\S")
    return next((h for a in ("docker_host", "docker_context", "container_host", "container_connection")
                 if (h := in_streams(view, a, lambda st, i: rx.search(st.toks[i].lower()) is not None))), None)


def _compose(st: Stream, i: int) -> int | None:
    """The index after `docker compose` / `docker-compose`, or None."""
    if ends(st.toks[i], "docker-compose"):
        return i
    if ends(st.toks[i], "docker") and nxt(st, i) is not None and st.toks[i + 1] == "compose":
        return i + 1
    return None


def compose_lifecycle(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        k = _compose(st, i)
        return k is not None and _after_flags(st, k, lambda s, j: _word_is(s, j, "restart", "stop", "kill", "down"))

    return in_streams(view, "docker", test)


def docker_lifecycle(view: View) -> Hit | None:
    def target(st: Stream, j: int) -> bool:
        return _word_is(st, j, "restart", "stop", "kill") or (
            st.toks[j] == "container" and _then(st, j, "restart", "stop", "kill"))

    return _docker(view, ("docker",), target)


def container_rm(view: View) -> Hit | None:
    def target(st: Stream, j: int) -> bool:
        return _word_is(st, j, "rm") or (st.toks[j] == "container" and _then(st, j, "rm", "remove"))

    return _docker(view, ("docker", "podman"), target)


def compose_rm(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        k = _compose(st, i)
        return k is not None and _after_flags(st, k, lambda s, j: _word_is(s, j, "rm"))

    return in_streams(view, "docker", test)


def volume_rm(view: View) -> Hit | None:
    return _docker(view, ("docker", "podman"), lambda st, j: st.toks[j] == "volume" and _then(
        st, j, "rm", "remove", "prune"))


def system_prune(view: View) -> Hit | None:
    return _docker(view, ("docker", "podman"), lambda st, j: (st.toks[j] == "container" and _then(st, j, "prune")) or (
        st.toks[j] == "system" and _then(st, j, "prune", "reset")))


def gateway_background(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        if not st.toks[i].endswith("gateway") or not _then(st, i, "run"):
            return False
        for j in range(i + 2, len(st.toks)):
            t = st.toks[j]
            if has(t, "disown") or has(t, "setsid"):
                return True
            if t in (SEP_BG, "&"):
                rest = [u for u in st.toks[j + 1:] if u != SEP_LINE]
                if not rest or rest[0] in ("\x00;", ";"):
                    return True
        return False

    return in_streams(view, "gateway", test)


def gateway_nohup(view: View) -> Hit | None:
    return in_streams(view, "nohup", lambda st, i: has(st.toks[i], "nohup") and any(
        st.toks[j].endswith("gateway") and _then(st, j, "run") for j in after(st, i, "all")))


def kill_hermes(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        return (has(st.toks[i], "pkill") or has(st.toks[i], "killall")) and any(
            has(st.toks[j], "hermes") or has(st.toks[j], "gateway") or has(st.toks[j], "cli.py")
            for j in after(st, i, "all"))

    return in_streams(view, "pkill", test) or in_streams(view, "killall", test)


def kill_pgrep(view: View, tick: bool = False) -> Hit | None:
    rx = re.compile(r"`\s*(?:pgrep|pidof)(?![a-z0-9_])" if tick else r"\$\(\s*(?:pgrep|pidof)(?![a-z0-9_])")

    def test(st: Stream, i: int) -> bool:
        if not has(st.toks[i], "kill"):
            return False
        opener = "`" if tick else "$("
        for j in range(i, len(st.toks)):
            t = st.toks[j]
            if rx.search(t[1:] if j == i else t) or (t.endswith(opener) and j + 1 < len(st.toks) and (
                    starts(st.toks[j + 1], "pgrep") or starts(st.toks[j + 1], "pidof"))):
                return True
        return False

    return in_streams(view, "kill", test)


def kill_backtick(view: View) -> Hit | None:
    return kill_pgrep(view, tick=True)


def launchctl_hermes(view: View) -> Hit | None:
    verbs = ("stop", "kickstart", "bootout", "unload", "kill", "disable", "remove")
    verb = in_streams(view, "launchctl", lambda st, i: ends(st.toks[i], "launchctl") and _then(st, i, *verbs), True)
    if verb is None:
        return None
    named = in_streams(view, "hermes", lambda st, i: has(st.toks[i], "hermes"), True)
    return verb if named is not None else None


def _copy_tail(st: Stream, j: int) -> bool:
    """`main`'s command tail: the word ends the input or a `;` / `&&` / `||` follows it."""
    k = j + 1
    return k >= len(st.toks) or st.toks[k] in ("\x00;", "\x00&&", "\x00||")


def _copy(view: View, test: object, tail: bool) -> Hit | None:
    def check(st: Stream, i: int) -> bool:
        if not any(has(st.toks[i], n) for n in ("cp", "mv", "install")):
            return False
        return any(callable(test) and test(st.toks[j].lower()) and (not tail or _copy_tail(st, j))
                   for j in after(st, i, "all"))

    return next((h for n in ("cp", "mv", "install") if (h := in_streams(view, n, check))), None)


def copy_system(view: View) -> Hit | None:
    return _copy(view, paths.system_config, tail=False)


def copy_project(view: View) -> Hit | None:
    return _copy(view, lambda p: paths.project_env(p) or paths.project_config(p), tail=True)


def copy_sensitive(view: View) -> Hit | None:
    return _copy(view, paths.sensitive_target, tail=True)


def store_delete(view: View) -> Hit | None:
    def path(v: str) -> bool:
        return paths.hermes_store_file(v) or paths.hermes_home_bare(v)

    return in_execs(view, ("rm", "unlink", "shred", "truncate"), lambda ex: any(path(v.lower()) for v in ex.args))


def store_move(view: View) -> Hit | None:
    def test(ex: Exec) -> bool:
        args = [v.lower() for v in ex.args]
        return any(paths.hermes_store_file(v) or (paths.hermes_home_bare(v) and k + 1 < len(args))
                   for k, v in enumerate(args))

    return in_execs(view, ("mv",), test)


def store_copy(view: View) -> Hit | None:
    return in_execs(view, ("cp", "install", "rsync"), lambda ex: bool(ex.args) and paths.hermes_store_root(
        ex.args[-1].lower()))


def store_dd(view: View) -> Hit | None:
    return in_execs(view, ("dd",), lambda ex: any(v.lower().startswith("of=") and paths.hermes_store_root(
        v[3:].lower()) for v in ex.args))


def store_tee(view: View) -> Hit | None:
    return in_execs(view, ("tee",), lambda ex: any(paths.hermes_store_root(v.lower()) for v in ex.args))


def store_sqlite(view: View) -> Hit | None:
    write = re.compile(r"(?<![a-z0-9_])(?:delete\s+from|drop\s+\w+|update\s+(?:or\s+\w+\s+)?\S+\s+(?:as\s+\S+\s+)?set"
                       r"|insert\s+(?:or\s+\w+\s+)?into|replace\s+into|alter\s+table|vacuum(?!\s+(?:\w+\s+)?into))"
                       r"(?![a-z0-9_])|\.restore(?![a-z0-9_])")

    def test(ex: Exec) -> bool:
        args = [v.lower() for v in ex.args]
        if not any(paths.hermes_store_file(v) for v in args):
            return False
        return any(r.heredoc is not None for r in ex.cmd.redirs) or write.search(" ".join(args)) is not None

    return in_execs(view, ("sqlite3",), test)


def _inplace(view: View, prog: tuple[str, ...], flag: object, target: object) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        if not any(ends(st.toks[i], p) if p == "sed" else has(st.toks[i], p) for p in prog):
            return False
        js = list(after(st, i, "all"))
        for k, j in enumerate(js):
            if (prog != ("sed",) or k == 0) and callable(flag) and flag(st.toks[j]):
                return any(callable(target) and target(st.toks[m].lower()) for m in js[k:] if m != j or True)
            if prog == ("sed",):
                return False
        return False

    return next((h for p in prog if (h := in_streams(view, p, test))), None)


def _sed_i(t: str) -> bool:
    return t.startswith("-") and not t.startswith("--") and "i" in t[1:].lower()


def _sed_long(t: str) -> bool:
    return re.match(r"--in-place(?![a-z0-9_])", t) is not None


def _perl_i(t: str) -> bool:
    return t.startswith("-") and re.search(r"i(?![a-z0-9_])", t[1:]) is not None


def _user_target(t: str) -> bool:
    return _sub(t, paths.user_sensitive)


def _system_target(t: str) -> bool:
    return paths.system_config(t)


def _hermes_target(t: str) -> bool:
    return _sub(t, lambda p: paths.hermes_file(p, "config.yaml") or paths.hermes_file(p, ".env"))


def _sub(t: str, test: object) -> bool:
    return callable(test) and any(test(t[k:]) for k in range(len(t)) if t[k] == "~")


def sed_user(view: View) -> Hit | None:
    return _inplace(view, ("sed",), _sed_i, _user_target)


def sed_user_long(view: View) -> Hit | None:
    return _inplace(view, ("sed",), _sed_long, _user_target)


def perl_user(view: View) -> Hit | None:
    return _inplace(view, ("perl", "ruby"), _perl_i, _user_target)


def sed_system(view: View) -> Hit | None:
    return _inplace(view, ("sed",), _sed_i, _system_target)


def sed_system_long(view: View) -> Hit | None:
    return _inplace(view, ("sed",), _sed_long, _system_target)


def sed_hermes(view: View) -> Hit | None:
    return _inplace(view, ("sed",), _sed_i, _hermes_target)


def sed_hermes_long(view: View) -> Hit | None:
    return _inplace(view, ("sed",), _sed_long, _hermes_target)


def perl_hermes(view: View) -> Hit | None:
    return _inplace(view, ("perl", "ruby"), _perl_i, _hermes_target)


def _git_tail(toks: list[str]) -> tuple[str, list[str]] | None:
    """The subcommand after `git` (toks[0]) and its global options, and the words after it. As in
    `main`, an unknown option may take one value when another option follows it."""
    j, n = 1, len(toks)
    while j < n and toks[j].startswith("-"):
        t = toks[j]
        if t in _GIT_VALUED:
            j += 2
        elif ("=" not in t and t not in _GIT_NO_VALUE and j + 2 < n and not toks[j + 1].startswith("-")
              and toks[j + 1] not in _GATED and toks[j + 2].startswith("-")):
            j += 2
        else:
            j += 1
    return (toks[j].lower(), toks[j + 1:]) if j < n else None


def _git(view: View, sub: str, test: Callable[[list[str]], bool]) -> Hit | None:
    def check(toks: list[str]) -> bool:
        tail = _git_tail(toks)
        return tail is not None and tail[0] == sub and test(tail[1])

    def text(st: Stream, i: int) -> bool:
        return ends(st.toks[i], "git") and check([st.toks[i], *(st.toks[k] for k in islice(after(st, i), 256))])

    return first(in_execs(view, ("git", "git.exe"), lambda ex: check([ex.name, *ex.args])),
                 in_streams(view, "git", text))


def _next_matches(args: list[str], rx: str, flags: int = 0) -> bool:
    return bool(args) and re.match(rx, args[0], flags) is not None


def git_reset(view: View) -> Hit | None:
    return _git(view, "reset", lambda a: _next_matches(a, r"--h(?:a(?:r(?:d)?)?)?(?![a-z0-9_])"))


def _push_args(args: list[str]) -> list[str]:
    """A push's own words: they end where a later `git ... push` starts."""
    for k in range(1, len(args)):
        if args[k] == "push" and ends(args[k - 1], "git"):
            return args[:k - 1]
    return args


def git_push_force(view: View) -> Hit | None:
    return _git(view, "push", lambda a: any(re.match(r"--forc[a-z]*(?![a-z0-9_])", t, re.I) for t in _push_args(a)))


def git_push_short(view: View) -> Hit | None:
    return _git(view, "push", lambda a: any(re.match(r"-(?!-)[a-np-z]*f[a-z]*(?![a-z0-9_])", t, re.I)
                                            for t in _push_args(a)))


def git_push_refspec(view: View) -> Hit | None:
    def test(a: list[str]) -> bool:
        args = _push_args(a)
        return any(t.startswith("+") and len(t) > 1 and (k == 0 or args[k - 1] not in ("-o", "--push-option"))
                   for k, t in enumerate(args))

    return _git(view, "push", test)


def git_clean(view: View) -> Hit | None:
    return _git(view, "clean", lambda a: bool(a) and a[0].startswith("-") and "f" in a[0].lower())


def git_branch_d(view: View) -> Hit | None:
    return _git(view, "branch", lambda a: _next_matches(a, r"-D(?![A-Za-z0-9_])"))


def _branch_flags(args: list[str], first_rx: str, then_rx: str) -> bool:
    seen = False
    for t in args:
        if seen and re.match(then_rx, t, re.I):
            return True
        seen = seen or re.match(first_rx, t, re.I) is not None
    return False


def git_branch_long(view: View) -> Hit | None:
    return _git(view, "branch", lambda a: _branch_flags(
        a, r"(?:-d|--delete)(?![a-z0-9_])", r"(?:-f|--force)(?![a-z0-9_])"))


def git_branch_force_first(view: View) -> Hit | None:
    return _git(view, "branch", lambda a: _branch_flags(
        a, r"(?:-f|--force)(?![a-z0-9_])", r"(?:-d|--delete)(?![a-z0-9_])"))


def hermes_config_set(view: View) -> Hit | None:
    key = re.compile(r"(?:approvals(?:\.[\w.-]+)*|command_allowlist)(?![a-z0-9_])")

    def test(ex: Exec) -> bool:
        args = [v.lower() for v in ex.args]
        if any(re.fullmatch(r"python[0-9.]*(?:\.exe)?", n) for n in ex.names):
            if "-m" not in args or args.index("-m") + 1 >= len(args) or args[args.index("-m") + 1] != "hermes_cli.main":
                return False
            args = args[args.index("-m") + 2:]
        k = 0
        while k < len(args) and args[k].startswith("-"):
            k += 2 if args[k] in _HERMES_VALUED else 1
        if k + 1 >= len(args) or args[k] != "config":
            return False
        k += 1
        while k < len(args) and args[k] in ("-p", "--profile"):
            k += 2
        if k >= len(args) or args[k] not in ("set", "unset"):
            return False
        rest = args[k + 1:]
        m = 0
        while m < len(rest) and rest[m].startswith("-"):
            m += 2 if rest[m] in ("-p", "--profile") else 1
        return m < len(rest) and key.match(rest[m].lstrip("\"'")) is not None

    names = ("hermes", "hermes.exe", "ai.hermes", *(f"python{v}" for v in ("", "3", "3.11", "3.12", "3.13", "3.14")))
    return in_execs(view, names, test)


__all__ = ["is_sep"]

"""Prompt rules for Hermes' own lifecycle and files, containers, git and file copies or edits."""

from __future__ import annotations

import re
from collections.abc import Callable

from hermes.tools.approval.detect import paths as paths
from hermes.tools.approval.detect.matchers import (
    Hit,
    TokTest,
    after,
    ahead,
    ends,
    first,
    has,
    in_execs,
    in_streams,
    later,
    nxt,
    starts,
)
from hermes.tools.approval.detect.view import SEP_BG, SEP_LINE, Exec, Stream, View

_GIT_VALUED = frozenset({"-c", "-C", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix",
                         "--config-env", "--attr-source"})
_GIT_NO_VALUE = frozenset({"--no-pager", "--paginate", "--bare", "--no-replace-objects", "--no-lazy-fetch",
                           "--no-optional-locks", "--no-advice", "--literal-pathspecs", "--glob-pathspecs",
                           "--noglob-pathspecs", "--icase-pathspecs", "--html-path", "--man-path", "--info-path",
                           "--version", "--help", "-p", "-P", "-v", "-h"})
_GATED = frozenset({"push", "reset", "clean", "branch"})
_GIT_WORDS = 128  # words read after one `git` in the text pass; a longer one is "too complex to scan"
_HERMES_VALUED = frozenset({"--profile", "-p", "--config", "--model", "-m", "--provider", "--reasoning",
                            "--toolsets", "-t", "--resume", "-r", "--skills", "-s", "--oneshot", "-z", "--usage-file",
                            "--in", "--cpu-profile"})


def _after_flags(st: Stream, i: int, test: Callable[[Stream, int], bool]) -> bool:
    """Some word after token `i` and a run of `main`'s global flags (each may take one non-flag
    value) passes `test(stream, index)`."""
    j = nxt(st, i)
    while j is not None:
        if test(st, j):
            return True
        if not st.toks[j].startswith("-") or st.toks[j] == "-":
            return False
        k = nxt(st, j)
        if k is not None and not st.toks[k].startswith("-"):
            if test(st, k):
                return True
            k = nxt(st, k)
        j = k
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


def _docker(view: View, names: tuple[str, ...], test: TokTest) -> Hit | None:
    def anchored(st: Stream, i: int) -> bool:
        return any(ends(st.toks[i], n) for n in names) and _after_flags(st, i, test)

    return next((h for n in names if (h := in_streams(view, n.split("-")[0], anchored))), None)


def _valued(st: Stream, j: int, *flags: str) -> bool:
    t = st.toks[j].lower()
    for f in flags:
        if t.startswith(f + "=") and len(t) > len(f) + 1:
            return True
        if t in (f, f + "=") and nxt(st, j) is not None:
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


def _not_newline(st: Stream, j: int) -> bool:
    return st.toks[j] != SEP_LINE


def gateway_background(view: View) -> Hit | None:
    def detached(st: Stream, j: int) -> bool:
        t = st.toks[j]
        if has(t, "disown") or has(t, "setsid"):
            return True
        nxt_word = ahead(st, j, _not_newline, "all") if t in (SEP_BG, "&") else -1
        return nxt_word is None or (nxt_word >= 0 and st.toks[nxt_word] in ("\x00;", ";"))

    return in_streams(view, "gateway", lambda st, i: st.toks[i].endswith("gateway") and _then(
        st, i, "run") and later(st, i + 1, detached, "all"))


def gateway_nohup(view: View) -> Hit | None:
    def run(st: Stream, j: int) -> bool:
        return st.toks[j].endswith("gateway") and _then(st, j, "run")

    return in_streams(view, "nohup", lambda st, i: has(st.toks[i], "nohup") and later(st, i, run, "all"))


def kill_hermes(view: View) -> Hit | None:
    def hermes(st: Stream, j: int) -> bool:
        return any(has(st.toks[j], n) for n in ("hermes", "gateway", "cli.py"))

    def test(st: Stream, i: int) -> bool:
        return (has(st.toks[i], "pkill") or has(st.toks[i], "killall")) and later(st, i, hermes, "all")

    return in_streams(view, "pkill", test) or in_streams(view, "killall", test)


def kill_pgrep(view: View, tick: bool = False) -> Hit | None:
    rx = re.compile(r"`\s*(?:pgrep|pidof)(?![a-z0-9_])" if tick else r"\$\(\s*(?:pgrep|pidof)(?![a-z0-9_])")
    opener = "`" if tick else "$("

    def lookup(st: Stream, j: int) -> bool:
        t = st.toks[j]
        return bool(rx.search(t)) or (t.endswith(opener) and j + 1 < len(st.toks) and (
            starts(st.toks[j + 1], "pgrep") or starts(st.toks[j + 1], "pidof")))

    return in_streams(view, "kill", lambda st, i: has(st.toks[i], "kill") and (
        bool(rx.search(st.toks[i][1:])) or (st.toks[i].endswith(opener) and lookup(st, i))
        or later(st, i, lookup, "all")))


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


def _copy(view: View, test: Callable[[str], bool], tail: bool) -> Hit | None:
    def target(st: Stream, j: int) -> bool:
        return test(st.toks[j].lower()) and (not tail or _copy_tail(st, j))

    def check(st: Stream, i: int) -> bool:
        return any(has(st.toks[i], n) for n in ("cp", "mv", "install")) and later(st, i, target, "all")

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


def _inplace(view: View, prog: tuple[str, ...], flag: Callable[[str], bool],
             target: Callable[[str], bool]) -> Hit | None:
    """sed: its first word is an in-place flag; perl/ruby: any later word is. A target follows."""
    def is_flag(st: Stream, j: int) -> bool:
        return flag(st.toks[j])

    def is_target(st: Stream, j: int) -> bool:
        return target(st.toks[j].lower())

    def test(st: Stream, i: int) -> bool:
        if prog == ("sed",):
            j = nxt(st, i) if ends(st.toks[i], "sed") else None
            return j is not None and flag(st.toks[j]) and later(st, j - 1, is_target, "all")
        j = ahead(st, i, is_flag, "all") if any(has(st.toks[i], p) for p in prog) else None
        return j is not None and later(st, j - 1, is_target, "all")

    return next((h for p in prog if (h := in_streams(view, p, test))), None)


def _sed_i(t: str) -> bool:
    return t.startswith("-") and "i" in t[1:].lower()


def _sed_long(t: str) -> bool:
    return re.match(r"--in-place(?![a-z0-9_])", t) is not None


def _perl_i(t: str) -> bool:
    return t.startswith("-") and re.search(r"i(?![a-z0-9_])", t[1:]) is not None


def _user_target(t: str) -> bool:
    return paths.USER_IN.search(t) is not None


def _system_target(t: str) -> bool:
    return paths.system_config(t)


def _hermes_target(t: str) -> bool:
    return paths.HERMES_IN.search(t) is not None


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
        valued = "=" not in t and t not in _GIT_NO_VALUE and j + 2 < n and toks[j + 2].startswith("-")
        j += 2 if t in _GIT_VALUED or (valued and not toks[j + 1].startswith("-") and toks[j + 1] not in _GATED) else 1
    if j >= n:
        return None
    sub, rest = toks[j].lower(), toks[j + 1:]
    if (m := re.fullmatch(r"(push|reset|clean|branch)(-.+)", sub)) is not None:
        return m.group(1), [m.group(2), *rest]  # `main` reads `branch-d-f` as branch then its flags
    return sub, rest


def _git(view: View, sub: str, test: Callable[[list[str]], bool]) -> Hit | None:
    def check(toks: list[str]) -> bool:
        tail = _git_tail(toks)
        return tail is not None and tail[0] == sub and test(tail[1])

    def text(st: Stream, i: int) -> bool:
        if not ends(st.toks[i], "git"):
            return False
        words = [st.toks[i]]
        for k in after(st, i):  # this git's words end where the next git starts
            if ends(st.toks[k], "git") or len(words) > _GIT_WORDS:
                view.limits.capped = len(words) > _GIT_WORDS
                break
            words.append(st.toks[k])
        return check(words)

    return first(in_execs(view, ("git", "git.exe"), lambda ex: check([ex.name, *ex.args])),
                 in_streams(view, "git", text))


def _next_matches(args: list[str], rx: str, flags: int = 0) -> bool:
    return bool(args) and re.match(rx, args[0], flags) is not None


def git_reset(view: View) -> Hit | None:
    return _git(view, "reset", lambda a: _next_matches(a, r"--h(?:a(?:r(?:d)?)?)?(?![a-z0-9_])"))


def git_push_force(view: View) -> Hit | None:
    return _git(view, "push", lambda a: any(re.match(r"--forc[a-z]*(?![a-z0-9_])", t, re.I) for t in a))


def git_push_short(view: View) -> Hit | None:
    return _git(view, "push", lambda a: any(re.match(r"-(?!-)[a-np-z]*f[a-z]*(?![a-z0-9_])", t, re.I)
                                            for t in a))


def git_push_refspec(view: View) -> Hit | None:
    def test(a: list[str]) -> bool:
        return any(t.startswith("+") and len(t) > 1 and (k == 0 or a[k - 1] not in ("-o", "--push-option"))
                   for k, t in enumerate(a))

    return _git(view, "push", test)


def git_clean(view: View) -> Hit | None:
    return _git(view, "clean", lambda a: bool(a) and a[0].startswith("-") and "f" in a[0].lower())


def git_branch_d(view: View) -> Hit | None:
    return _git(view, "branch", lambda a: _next_matches(a, r"-D(?![A-Za-z0-9_])"))


def _branch_flags(args: list[str], first_rx: str, then_rx: str) -> bool:
    return re.search(first_rx + ".*?" + then_rx, " ".join(args), re.I) is not None


def git_branch_long(view: View) -> Hit | None:
    return _git(view, "branch", lambda a: _branch_flags(
        a, r"(?:-d|--delete)\b", r"(?:-f|--force)\b"))


def git_branch_force_first(view: View) -> Hit | None:
    return _git(view, "branch", lambda a: _branch_flags(
        a, r"(?:-f|--force)\b", r"(?:-d|--delete)\b"))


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

    names = ("hermes", "hermes.exe", "ai.hermes", *(f"python{v}{x}" for v in ("", "3", "3.11", "3.12", "3.13", "3.14")
                                                     for x in ("", ".exe")))
    return in_execs(view, names, test)



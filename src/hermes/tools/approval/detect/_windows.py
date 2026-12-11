"""Windows prompt rules: cmd and PowerShell deletes, disk and boot tools, registry and services.

Hermes may run a command through cmd or PowerShell, so these read the same token streams as the
POSIX text rules (a Windows path's backslashes are read as separators in a second stream).
"""

from __future__ import annotations

import re

from hermes.tools.approval.detect._launch import ssh_remote
from hermes.tools.approval.detect._rx import lazy
from hermes.tools.approval.detect._match import Hit, after, ends, has, in_execs, in_streams, is_sep, nxt, starts
from hermes.tools.approval.detect._view import POWERSHELLS, SEP_LINE, SEP_PIPE, Exec, Stream, View

PS_DELETE = ("remove-item", "rmdir", "erase", "del", "rd", "ri", "rm")
_RECURSE = lazy(r"-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?(?![a-z0-9_])", re.IGNORECASE)
_FORCE = lazy(r"-fo(?:r(?:c(?:e)?)?)?(?![a-z0-9_])", re.IGNORECASE)
_FORCE_F = lazy(r"-f(?:o(?:r(?:c(?:e)?)?)?)?(?![a-z0-9_])", re.IGNORECASE)
_FETCH = ("iwr", "invoke-webrequest", "invoke-restmethod", "irm", "curl", "wget")
_REG_VERBS = frozenset({"sp", "si", "ni", "set-item", "new-item", "md", "mkdir"})
_VERB = r"(?:remove-item|rmdir|erase|del|rd|ri|rm)(?![\w-])"
_PS_LATER = lazy(r"(?:powershell|pwsh)(?:\.exe)?(?:\s+-\S+)*\s+(?:\"[^\"\n]*|'[^'\n]*)[|;{(]\s*" + _VERB)
_ALIAS_PIPE = lazy(r"\|\s*" + _VERB + r"[^\n;|&]*\s(?:-r(?:e(?:c(?:u(?:r(?:s(?:e)?)?)?)?)?)?|-fo(?:r(?:c(?:e)?)?)?)\b")
_REG_PATH = lazy(r"hk(?:cu|lm|cr|u|cc):|registry::")


def _starts_any(tok: str, names: tuple[str, ...]) -> bool:
    return any(starts(tok, n) for n in names)


def _ends_any(tok: str, names: tuple[str, ...]) -> bool:
    return any(ends(tok, n) for n in names)


def _anchored(view: View, names: tuple[str, ...], test: object) -> Hit | None:
    """Tokens closing with one of `names` (`\\bname`), then `test(stream, index)`."""
    for name in names:
        hit = in_streams(view, name.split("-")[0].split(".")[0],
                         lambda st, i, n=name: ends(st.toks[i], n) and callable(test) and bool(test(st, i)))
        if hit is not None:
            return hit
    return None


def _mentioned(view: View, name: str, test: object = None) -> Hit | None:
    """`\\bname\\b` in some token, then `test(stream, index)` if given."""
    return in_streams(view, name.split("-")[0].split(".")[0], lambda st, i: has(st.toks[i], name) and (
        test is None or (callable(test) and bool(test(st, i)))))


def _later(st: Stream, i: int, rx: re.Pattern[str], stop: str = "line") -> bool:
    return any(rx.match(st.toks[j]) for j in after(st, i, stop))


def _next(st: Stream, i: int, test: object) -> bool:
    j = nxt(st, i)
    return j is not None and callable(test) and bool(test(st.toks[j]))


def cmd_delete(view: View) -> Hit | None:
    return _anchored(view, ("cmd", "cmd.exe"), lambda st, i: _next(st, i, lambda t: t in ("/c", "/k")) and any(
        any(has(st.toks[j], v) for v in ("del", "erase", "rd", "rmdir")) for j in after(st, i + 1, "all")))


def ps_delete(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        j = nxt(st, i)
        while j is not None and st.toks[j].startswith("-"):
            j = nxt(st, j)
        return j is not None and _starts_any(st.toks[j].lstrip("\"'"), PS_DELETE)

    return _anchored(view, ("powershell", "pwsh", "powershell.exe", "pwsh.exe"), test)


def _script_text(ex: Exec) -> str:
    """The words a PowerShell or ssh command line hands on, as written (quotes kept)."""
    if ex.is_("ssh"):
        return ssh_remote([w.raw for w in ex.argv]) or ""
    return " ".join(["pwsh", *(w.raw for w in ex.argv[1:])])


def ps_delete_later(view: View) -> Hit | None:
    def test(ex: Exec) -> bool:
        if ex.is_(*POWERSHELLS, "ssh"):
            return _PS_LATER.search(_script_text(ex).lower()) is not None
        return ex.carrier in {p.removesuffix(".exe") for p in POWERSHELLS} | {"cmd"} and (
            ex.cmd is not ex.cmd.script.cmds[0])

    return in_execs(view, (*PS_DELETE, *POWERSHELLS, "ssh"), test)


def ps_encoded(view: View) -> Hit | None:
    rx = re.compile(r"-(?:encodedcommand|enc|e)(?![a-z0-9_])", re.IGNORECASE)
    for name in ("powershell", "pwsh"):
        hit = _mentioned(view, name, lambda st, i: _later(st, i, rx, "all"))
        if hit is not None:
            return hit
    return None


def remove_item(view: View) -> Hit | None:
    return _mentioned(view, "remove-item", lambda st, i: any(
        _RECURSE.match(st.toks[j]) or _FORCE.match(st.toks[j]) for j in after(st, i)))


def alias_after_pipe(view: View) -> Hit | None:
    def test(ex: Exec) -> bool:
        if ex.is_("ssh"):
            return _ALIAS_PIPE.search(_script_text(ex).lower()) is not None
        return ex.cmd.piped and any(_RECURSE.match(v) or _FORCE.match(v) for v in ex.args)

    return in_execs(view, (*PS_DELETE, "ssh"), test)


def del_switch(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        j = nxt(st, i)
        while j is not None and re.fullmatch(r"/[a-z]", st.toks[j]):
            if st.toks[j] in ("/s", "/q"):
                return True
            j = nxt(st, j)
        return j is not None and re.match(r"/[sq](?![a-z0-9_])", st.toks[j]) is not None

    return _anchored(view, ("del", "erase", "rd", "rmdir"), test)


def _pipes_into(st: Stream, i: int, names: tuple[str, ...]) -> bool:
    toks = st.toks
    for j in range(i + 1, len(toks)):
        t = toks[j]
        if t == SEP_LINE:
            return False
        if t in (SEP_PIPE, "|"):
            if j + 1 < len(toks) and not is_sep(toks[j + 1]) and _starts_any(toks[j + 1], names):
                return True
        elif "|" in t:
            rest = t.rsplit("|", 1)[1]
            if (rest and _starts_any(rest, names)) or (not rest and j + 1 < len(toks) and _starts_any(
                    toks[j + 1], names)):
                return True
    return False


def iwr_iex(view: View) -> Hit | None:
    for fetch in _FETCH:
        hit = _mentioned(view, fetch, lambda st, i: _pipes_into(st, i, ("iex", "invoke-expression")))
        if hit is not None:
            return hit
    return None


def iex_iwr(view: View) -> Hit | None:
    glued = re.compile(r"(?:^|[^\w-])(?:iex|invoke-expression)\s*\(\s*(?:iwr|invoke-webrequest|invoke-restmethod|irm)"
                       r"(?![a-z0-9_])")

    def test(st: Stream, i: int) -> bool:
        t = st.toks[i]
        if glued.search(t):
            return True
        if not (ends(t.rstrip("("), "iex") or ends(t.rstrip("("), "invoke-expression")):
            return False
        j = i + 1
        return j < len(st.toks) and _starts_any(st.toks[j].lstrip("("), _FETCH[:4]) and (
            t.endswith("(") or st.toks[j].startswith("(") or not st.ends[i] or True)

    return next((h for a in ("iex", "invoke") if (h := in_streams(view, a, test))), None)


def taskkill(view: View) -> Hit | None:
    return _mentioned(view, "taskkill", lambda st, i: _later(st, i, re.compile(r"/f(?![a-z0-9_])", re.I)))


def stop_process(view: View) -> Hit | None:
    return _mentioned(view, "stop-process", lambda st, i: _later(st, i, _FORCE_F))


def format_volume(view: View) -> Hit | None:
    return _mentioned(view, "format-volume")


def clear_disk(view: View) -> Hit | None:
    return _mentioned(view, "clear-disk")


def diskpart(view: View) -> Hit | None:
    return _mentioned(view, "diskpart")


def format_drive(view: View) -> Hit | None:
    return _anchored(view, ("format", "format.com"), lambda st, i: _next(
        st, i, lambda t: re.match(r"[a-z]:", t) is not None))


def cipher(view: View) -> Hit | None:
    return _anchored(view, ("cipher",), lambda st, i: _next(st, i, lambda t: re.match(r"/w(?![a-z0-9_])", t)))


def icacls_everyone(view: View) -> Hit | None:
    who = re.compile(r"(?<![a-z0-9_])(?:everyone|todos|jeder)(?![a-z0-9_])|\*s-1-1-0(?![a-z0-9_])")

    def test(st: Stream, i: int) -> bool:
        rest = list(after(st, i, "line"))
        for k, j in enumerate(rest):
            if re.match(r"/grant(?![a-z0-9_])", st.toks[j]):
                tail = [st.toks[m] for m in rest[k:]]
                return any(who.search(t) for t in tail) or "tout le monde" in " ".join(tail)
        return False

    return _mentioned(view, "icacls", test)


def icacls_reset(view: View) -> Hit | None:
    return _mentioned(view, "icacls", lambda st, i: _later(st, i, re.compile(r"/reset(?![a-z0-9_])")))


def vssadmin(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        return any(has(st.toks[j], "delete") and ends(st.toks[j], "delete") and _next(
            st, j, lambda t: starts(t, "shadows")) for j in after(st, i, "line"))

    return _mentioned(view, "vssadmin", test)


def wmic(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        seen = False
        for j in after(st, i):
            seen = seen or starts(st.toks[j], "shadowcopy")
            if seen and starts(st.toks[j], "delete"):
                return True
        return False

    return _anchored(view, ("wmic", "wmic.exe"), test)


def wbadmin(view: View) -> Hit | None:
    return _mentioned(view, "wbadmin", lambda st, i: any(has(st.toks[j], "delete") for j in after(st, i, "line")))


def bcdedit(view: View) -> Hit | None:
    return _mentioned(view, "bcdedit", lambda st, i: _later(st, i, re.compile(r"/set(?![a-z0-9_])")))


def reg_delete(view: View) -> Hit | None:
    return _anchored(view, ("reg", "reg.exe"), lambda st, i: _next(st, i, lambda t: starts(t, "delete")))


def reg_property_delete(view: View) -> Hit | None:
    return _mentioned(view, "remove-itemproperty", lambda st, i: _later(st, i, _FORCE))


def reg_write(view: View) -> Hit | None:
    verbs = ("add", "import", "copy", "restore", "load", "unload")
    return _anchored(view, ("reg", "reg.exe"), lambda st, i: _next(st, i, lambda t: _starts_any(t, verbs)))


def regedit(view: View) -> Hit | None:
    return _anchored(view, ("regedit", "regedit.exe"), lambda st, i: _next(
        st, i, lambda t: re.match(r"[/-]s(?![a-z0-9_])", t, re.I)))


def reg_path_write(view: View) -> Hit | None:
    def test(st: Stream, i: int) -> bool:
        t = st.toks[i].lower()
        verb = next((v for v in _REG_VERBS if t.endswith(v) and (len(t) == len(v) or not (
            t[-len(v) - 1].isalnum() or t[-len(v) - 1] in "_."))), None)
        if verb is None:
            return False
        for j in after(st, i):
            if st.toks[j].lower() in _REG_VERBS:
                return False
            if _REG_PATH.search(st.toks[j].lower()):
                return True
        return False

    return next((h for a in ("sp", "si", "ni", "item", "md", "mkdir") if (h := in_streams(view, a, test))), None)


def setx(view: View) -> Hit | None:
    return _anchored(view, ("setx", "setx.exe"), lambda st, i: _next(st, i, lambda t: t[:1] not in ";&|"))


def item_property_write(view: View) -> Hit | None:
    return _mentioned(view, "set-itemproperty") or _mentioned(view, "new-itemproperty")


def stop_service(view: View) -> Hit | None:
    return _mentioned(view, "stop-service", lambda st, i: _later(st, i, _FORCE_F))


def sc_stop(view: View) -> Hit | None:
    return _anchored(view, ("sc", "sc.exe"), lambda st, i: _next(
        st, i, lambda t: starts(t, "stop") or starts(t, "delete")))


def ssh_keys(view: View) -> Hit | None:
    rx = re.compile(r"(?<![a-z0-9_])users[\\/][^\\/\s]+[\\/]\.ssh(?![a-z0-9_])")
    return in_streams(view, "users", lambda st, i: rx.search(st.toks[i].lower()) is not None)


def hermes_secrets(view: View) -> Hit | None:
    rx = re.compile(r"(?<![a-z0-9_])appdata[\\/](?:local|roaming)[\\/]hermes")
    env = re.compile(r"\.env(?![a-z0-9_])")

    def test(st: Stream, i: int) -> bool:
        m = rx.search(st.toks[i].lower())
        if m is None:
            return False
        return bool(env.search(st.toks[i][m.end():])) or any(env.search(st.toks[j]) for j in after(st, i, "line"))

    return in_streams(view, "appdata", test)

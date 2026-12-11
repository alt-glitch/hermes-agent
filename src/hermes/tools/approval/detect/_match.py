"""Small matchers the rules share: word boundaries on one token, walks over a token stream, and
searches over the programs a view runs. A hit is `(tier, text)`: the lowest tier wins, so a
match `main` sees on its first read of the line ranks before one it only finds after peeling."""

from __future__ import annotations

from collections.abc import Callable, Iterator

from hermes.tools.approval.detect._lex import Cmd, Word
from hermes.tools.approval.detect._rx import Lazy
from hermes.tools.approval.detect._view import SEP_LINE, SEP_PIPE, Exec, Stream, View

type Hit = tuple[int, str]
type TokTest = Callable[[Stream, int], bool]
type StrTest = Callable[[str], object]
type StreamTest = Callable[[Stream, int], bool]
type ExecTest = Callable[[Exec], bool]


def wch(c: str) -> bool:
    return c.isalnum() or c == "_"


def ends(tok: str, name: str) -> bool:
    """`\\bname` closing the token (the token may be a path or carry a prefix like `x.`)."""
    t = tok.lower()
    return t.endswith(name) and (len(t) == len(name) or not wch(t[-len(name) - 1]))


def starts(tok: str, name: str) -> bool:
    """The token opens with `name\\b`."""
    t = tok.lower()
    return t.startswith(name) and (len(t) == len(name) or not wch(t[len(name)]))


def has(tok: str, name: str) -> bool:
    """`\\bname\\b` anywhere in the token."""
    t = tok.lower()
    i = t.find(name)
    while i >= 0:
        j = i + len(name)
        if (i == 0 or not wch(t[i - 1])) and (j == len(t) or not wch(t[j])):
            return True
        i = t.find(name, i + 1)
    return False


def is_sep(tok: str) -> bool:
    return tok[:1] == "\x00"


def after(st: Stream, i: int, stop: str = "seg") -> Iterator[int]:
    """Indexes after `i`: to the end of the simple command (`seg`), of the line (`line`), or of all."""
    toks = st.toks
    for j in range(i + 1, len(toks)):
        t = toks[j]
        if t[:1] == "\x00" and (stop == "seg" or (stop == "line" and t == SEP_LINE)):
            return
        if t[:1] != "\x00":
            yield j


def ahead(st: Stream, i: int, pred: TokTest, stop: str = "seg", key: object = None) -> int | None:
    """The first token after `i` passing `pred` before the next `stop` boundary ("seg", "line",
    "pipe" or "all"). One right-to-left pass per stream and predicate answers every anchor, so a
    rule stays linear however often its anchor word repeats; `pred` must outlive the rule call."""
    key = (key or pred, stop)
    table = st.memo.get(key)
    if table is None:
        table = [None] * (len(st.toks) + 1)
        found: int | None = None
        for j in range(len(st.toks) - 1, -1, -1):
            t = st.toks[j]
            if t[:1] == "\x00" and (stop == "seg" or (stop == "line" and t == SEP_LINE) or (
                    stop == "pipe" and t == SEP_PIPE)):
                found = None
            elif pred(st, j):
                found = j
            table[j] = found
        st.memo[key] = table
    return table[i + 1] if i + 1 < len(table) else None


def later(st: Stream, i: int, pred: TokTest, stop: str = "seg") -> bool:
    return ahead(st, i, pred, stop) is not None


def later_rx(st: Stream, i: int, rx: Lazy, stop: str = "seg") -> bool:
    """`later` for a token pattern (`rx.match`), cached by the pattern itself."""
    return ahead(st, i, lambda s, j: rx.match(s.toks[j]) is not None, stop, key=rx) is not None


def tok(test: Callable[[str], object]) -> TokTest:
    """A token test as a stream predicate (make it once per rule call, so `ahead` caches it)."""
    return lambda st, j: bool(test(st.toks[j]))


def flag(st: Stream, j: int) -> bool:
    return st.toks[j].startswith("-")


def word(st: Stream, j: int) -> bool:
    return not st.toks[j].startswith("-")


def flags_then(st: Stream, i: int, pred: TokTest) -> bool:
    """After token `i`, a run of option tokens and the word that ends it: one passes `pred`."""
    hit, end = ahead(st, i, pred), ahead(st, i, word)
    return hit is not None and (end is None or hit <= end)


def nxt(st: Stream, i: int) -> int | None:
    j = i + 1
    return j if j < len(st.toks) and not is_sep(st.toks[j]) else None


def snippet(st: Stream, i: int) -> str:
    return " ".join(t for t in st.toks[i:i + 10] if not is_sep(t))


def in_streams(view: View, anchor: str, test: StreamTest, inert: bool = False) -> Hit | None:
    best: Hit | None = None
    for st in view.streams:
        if (st.inert and not inert) or (best is not None and best[0] <= st.tier):
            continue
        for i in st.find(anchor):
            if test(st, i):
                best = (st.tier, snippet(st, i))
                break
    return best


def in_execs(view: View, names: tuple[str, ...], test: ExecTest, inert: bool = False) -> Hit | None:
    best: Hit | None = None
    for ex in view.named(*names):
        if (ex.inert and not inert) or (best is not None and best[0] <= ex.tier):
            continue
        if test(ex):
            best = (ex.tier, ex.cmd.text)
    return best


def in_cmds(view: View, test: Callable[[Cmd], bool], inert: bool = False) -> Hit | None:
    best: Hit | None = None
    for cmd, tier, is_inert in view.cmds:
        if (is_inert and not inert) or (best is not None and best[0] <= tier):
            continue
        if test(cmd):
            best = (tier, cmd.text)
    return best


def first(*hits: Hit | None) -> Hit | None:
    found = [h for h in hits if h is not None]
    return min(found, key=lambda h: h[0]) if found else None


def operands(ex: Exec) -> list[Word]:
    """Arguments that are not options; after `--` every word is an operand."""
    out: list[Word] = []
    options = True
    for w in ex.argv[1:]:
        if options and w.value == "--":
            options = False
        elif not (options and w.value.startswith("-") and w.value != "-"):
            out.append(w)
    return out


def path_of(w: Word) -> str:
    """The word as a path. A `*` quoted apart from the rest is a literal name (`"$HOME"/"*"`); a
    wholly quoted root glob (`"/*"`) fails closed, as in `main`."""
    whole = w.raw[:1] in "'\"" and w.raw.count(w.raw[:1]) == 2 and w.raw.endswith(w.raw[:1])
    return w.value.lower() if w.glob or whole else w.value.lower().replace("*", "\x01")


def win_path(w: Word) -> str:
    """The word as a Windows shell reads it: backslashes are path separators, not escapes."""
    if "\\" not in w.raw:
        return w.value.lower().rstrip()
    return w.raw.replace('"', "").replace("'", "").replace("\\", "/").lower().rstrip()


def flag_letters(v: str) -> str:
    """The letters of a single-dash option bundle (`-rf` -> `rf`), else ``""``."""
    return v[1:] if v.startswith("-") and not v.startswith("--") and len(v) > 1 else ""


def pipe_after(st: Stream, j: int) -> int | None:
    """If token `j` is or ends with a pipe, the index of the token the pipe feeds."""
    t = st.toks[j]
    if t == "\x00|" or t == "|" or t == "|&":
        return j + 1 if j + 1 < len(st.toks) and not is_sep(st.toks[j + 1]) else None
    return None


def redirect_targets(st: Stream) -> Iterator[tuple[int, str]]:
    """Every `>`-redirect target the token stream spells, quoted prose included, as `main` reads it."""
    toks = st.toks
    for j, t in enumerate(toks):
        if is_sep(t) or ">" not in t:
            continue
        rest = t[t.rindex(">") + 1:].lstrip("|")
        if rest:
            yield j, rest
        elif j + 1 < len(toks) and not is_sep(toks[j + 1]):
            yield j, toks[j + 1]

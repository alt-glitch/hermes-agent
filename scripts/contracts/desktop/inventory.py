"""The desktop's feature inventory: one row per thing a user of `main`'s desktop app can do or see.

Generated from `main`'s own tables (read-only), never typed by hand. Writes, in this tree:

- `contracts/parity/inventory/desktop.tsv`  the rows, in the parity ledger's format
- `contracts/desktop/operations.tsv`        every backend operation `main`'s desktop uses, grouped
- `contracts/desktop/libraries.tsv`         every runtime dependency of `main`'s desktop and its job
- `contracts/desktop/INVENTORY-GENERATED.md` the counts and one table per area

Inputs besides `main`: `contracts/desktop/seam.json` (operations and their call-site files, made by
`seam.py`; regenerate it first if `main` moved), `contracts/desktop/INVENTORY.md` (the hand-written
D/M/C/F ids), `contracts/desktop/index.json` (the screenshot judge's captures), the newest full judge log,
and two hand-kept data files: `contracts/desktop/groups.tsv` (group merges that are judgment) and
`contracts/desktop/wire-map.tsv` (meaning-matches of `main`'s operations on this tree's wire).

    python3 scripts/contracts/desktop/inventory.py --main /home/dev/workspaces/_refs/hermes-baseline

Standard library only; deterministic (every list sorted; no clock, no environment in the output).
"""

import argparse
import collections
import fnmatch
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import seam

AREAS = (
    "conversation",
    "sessions",
    "settings",
    "shell",
    "capabilities",
    "cron",
    "messaging",
    "onboarding",
    "profiles",
    "main-process",
    "other",
)
KINDS = (
    "window",
    "route",
    "overlay",
    "dialog",
    "settings-page",
    "setting",
    "command",
    "shortcut",
    "slash",
    "menu-item",
    "ipc",
    "extension",
    "feature",
    "library",
    "scenario",
)
STATES = ("proven", "built", "absent")

# ── Areas: one table from `main`'s paths (relative to apps/desktop) to the fixed areas ─────────────
# First match wins. A path no directory rule claims falls to the keyword table on its file name.
AREA_BY_PATH = (
    (r"^electron/", "main-process"),
    (r"^src/plugins/hermes-bots/", "messaging"),
    (r"^src/plugins/", "other"),
    (r"^src/app/settings/", "settings"),
    (r"^src/app/(agent-settings|agents|profiles)/", "profiles"),
    (r"^src/app/(capabilities|learning)/", "capabilities"),
    (r"^src/app/(cron|routines)/", "cron"),
    (r"^src/app/(messaging|webhooks|gateway)/", "messaging"),
    (r"^src/app/chat/sidebar/|^src/app/(session-switcher|session-picker-overlay|open-session)", "sessions"),
    (r"^src/app/chat/right-rail/|^src/app/right-sidebar/", "shell"),
    (r"^src/app/(chat|session)/|^src/components/(assistant-ui|chat)/", "conversation"),
    (
        r"^src/app/(artifacts|library|starmap|inbox|command-center|session-import|pet-generate|pet-overlay)/",
        "other",
    ),
    (r"^src/components/(onboarding|free-tier)/|^src/components/desktop-install", "onboarding"),
    (r"^src/app/(quick-entry|hud|wake-indicator)/", "shell"),
)
AREA_BY_KEYWORD = (
    (r"cron|routine", "cron"),
    (r"agent-settings|profile", "profiles"),
    (r"skill|toolset|mcp|connector|capabilit|catalog|plugin|learning", "capabilities"),
    (r"messaging|webhook|bot|platform|pairing|relay", "messaging"),
    (r"onboarding|first-run|setup|install|sign-?in|provider|free-tier|oauth", "onboarding"),
    (r"kanban|starmap|artifact|library|inbox|command-center|session-import|design-system|pet|billing|usage", "other"),
    (
        r"composer|transcript|message|approval|clarify|attachment|voice|prompt|thread|reasoning|tool|chat|slash",
        "conversation",
    ),
    (r"session|sidebar|tab|search|archive|pin", "sessions"),
    (r"settings|config|preference", "settings"),
)


def area_of_path(rel: str) -> str:
    """The area of a `main` path (relative to apps/desktop): directory table, then file-name keywords."""
    for pattern, area in AREA_BY_PATH:
        if re.search(pattern, rel):
            return area
    return area_of_words(Path(rel).name, "shell")


def area_of_words(words: str, default: str) -> str:
    """The area a name or title talks about (keyword table), else `default`."""
    low = words.lower()
    for pattern, area in AREA_BY_KEYWORD:
        if re.search(pattern, low):
            return area
    return default


def majority_area(paths: list[str], default: str) -> str:
    """The area most call-site files fall in; ties broken by the order of AREAS."""
    counts = collections.Counter(area_of_path(p) for p in paths)
    if not counts:
        return default
    return min(counts, key=lambda a: (-counts[a], AREAS.index(a)))


# ── Rows ───────────────────────────────────────────────────────────────────────────────────────────


@dataclass
class Row:
    id: str
    label: str
    where: str
    kind: str
    area: str
    needs: set[str] = field(default_factory=set)
    judge: str = ""
    state: str = "absent"
    tests: list[str] = field(default_factory=list)
    # evidence keys (not written): literals this tree must hold for `built`, captures for `proven`
    evidence: list[str] = field(default_factory=list)
    captures: list[tuple[str, str]] = field(default_factory=list)
    homes: list[str] = field(default_factory=list)
    flow: bool = False


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80] or "x"


def kebab(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])([A-Z])", r"-\1", name).lower()


def camel(segment: str) -> str:
    head, *rest = segment.split("_")
    return head + "".join(p[:1].upper() + p[1:] for p in rest)


class Main:
    """`main`'s checkout, read-only: file text by path, `path:line` lookups."""

    def __init__(self, root: Path):
        self.root = root
        self.desktop = root / "apps/desktop"
        self._text: dict[str, str] = {}

    def text(self, rel: str) -> str:
        if rel not in self._text:
            self._text[rel] = (self.desktop / rel).read_text(errors="replace")
        return self._text[rel]

    def lines(self, rel: str) -> list[str]:
        return self.text(rel).split("\n")

    def where(self, rel: str, line: int) -> str:
        return f"apps/desktop/{rel}:{line}"

    def find(self, rel: str, needle: str, default: int = 1) -> int:
        for i, line in enumerate(self.lines(rel), 1):
            if needle in line:
                return i
        return default

    def sources(self, sub: str) -> list[str]:
        return [p.relative_to(self.desktop).as_posix() for p in seam.source_files(self.desktop / sub)]


# ── Object-literal flattening (locale catalog, FIELD_LABELS, HermesConfig) ─────────────────────────

KEY = r"(?:'(?P<q>[^']+)'|\"(?P<dq>[^\"]+)\"|(?P<id>[A-Za-z_$][\w$]*))\??"
OPEN = re.compile(rf"^(?P<ind>\s*){KEY}\s*:\s*(?:\{{|Record<[^>]*>\s*&\s*\{{)\s*$")
LEAF = re.compile(rf"^(?P<ind>\s*){KEY}\s*:\s*(?P<rest>.*?),?\s*$")
STRING = re.compile(r"^'((?:[^'\\]|\\.)*)'|^\"((?:[^\"\\]|\\.)*)\"|^`([^`$]*)`")
SPREAD = re.compile(r"^\s*\.\.\.([A-Za-z_$][\w$.]*)")


def key_of(m: re.Match) -> str:
    return m.group("q") or m.group("dq") or m.group("id")


def flatten_block(lines: list[str], start: int) -> tuple[dict[str, str], dict[str, str]]:
    """Flatten the object literal opening at `lines[start]` by indentation.

    Returns (leaves, refs): leaves map `a.b.c` to the literal string (or the raw expression), refs map
    a path to an identifier it is set to or spread from (`key: enApproval`, `...enBoot`)."""
    base = len(lines[start]) - len(lines[start].lstrip())
    stack: list[tuple[int, str]] = []
    leaves: dict[str, str] = {}
    refs: dict[str, str] = {}
    i = start + 1
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if stripped and indent <= base and stripped[0] in "})]":
            break
        if not stripped or stripped.startswith(("//", "/*", "*")):
            i += 1
            continue
        while stack and stack[-1][0] >= indent:
            stack.pop()
        prefix = ".".join(k for _, k in stack)
        join = (prefix + ".") if prefix else ""
        if m := OPEN.match(line):
            stack.append((indent, key_of(m)))
        elif m := SPREAD.match(line):
            refs[prefix + "..." + m.group(1)] = m.group(1)
        elif m := LEAF.match(line):
            rest = m.group("rest")
            path = join + key_of(m)
            if rest == "" and i + 1 < len(lines):
                rest = lines[i + 1].strip().rstrip(",")
                i += 1
            if s := STRING.match(rest):
                leaves[path] = next(g for g in s.groups() if g is not None)
            elif re.fullmatch(r"[A-Za-z_$][\w$]*(\.[\w$]+)*", rest) and rest not in ("true", "false", "null"):
                refs[path] = rest
            else:
                leaves[path] = rest
        i += 1
    return leaves, refs


class Locale:
    """`main`'s English catalog flattened to `a.b.c -> string` (en.ts and the en_*.ts it imports)."""

    def __init__(self, m: Main):
        consts: dict[str, tuple[dict, dict]] = {}
        for path in sorted((m.desktop / "src/i18n").glob("en*.ts")):
            rel = path.relative_to(m.desktop).as_posix()
            lines = m.lines(rel)
            for i, line in enumerate(lines):
                if c := re.match(r"^export const (\w+)(?::[^=]+)?=\s*\{\s*$", line):
                    consts[c.group(1)] = flatten_block(lines, i)
        self.flat: dict[str, str] = {}
        self._expand("", "en", consts, 0)

    def _expand(self, prefix: str, name: str, consts: dict, depth: int) -> None:
        root, _, sub = name.partition(".")
        if root not in consts or depth > 4:
            return
        leaves, refs = consts[root]
        cut = (sub + ".") if sub else ""
        for path, value in leaves.items():
            if path.startswith(cut):
                self.flat[prefix + path[len(cut) :]] = value
        for path, target in refs.items():
            if not path.startswith(cut) and "..." not in path:
                continue
            here = path[len(cut) :] if path.startswith(cut) else path
            if "..." in here:
                head = here.split("...")[0]
                self._expand(prefix + (head + "." if head else ""), target, consts, depth + 1)
            else:
                self._expand(prefix + here + ".", target, consts, depth + 1)

    def get(self, path: str) -> str:
        value = self.flat.get(path, "")
        return value if value and not value.startswith(("(", "[", "{")) and "=>" not in value else ""

    def expr(self, expression: str) -> str:
        """The English string of a label expression: `'text'`, `t.a.b`, `t.t('a.b')`."""
        expression = expression.strip().rstrip(",")
        if s := STRING.match(expression):
            return next(g for g in s.groups() if g is not None)
        if e := re.match(r"t\.([\w.]+)$", expression):
            return self.get(e.group(1))
        if e := re.match(r"t\.t\('([^']+)'\)", expression):
            return self.get(e.group(1))
        return ""

    def suffix(self, key: str, under: str = "") -> str:
        """The first catalog string whose path ends with `.key` (optionally under a prefix)."""
        for path in sorted(self.flat):
            if path.endswith("." + key) and path.startswith(under) and (value := self.get(path)):
                return value
        return ""


# ── Extractors, one per kind ───────────────────────────────────────────────────────────────────────

WINDOW_HOMES = {
    "main": ["src/app/chat", "src/app/shell"],
    "secondary": ["src/app/chat"],
    "hud": ["src/app/hud"],
    "browser": ["src/app/chat/browser-popout-shell.tsx", "src/app/chat/right-rail"],
    "overlay": ["src/app/pet-overlay"],
    "quick": ["src/app/quick-entry"],
    "wake": ["src/app/wake-indicator"],
}
# This tree's names for the same thing where it renamed it (read from apps/desktop/ipc/boot.ts).
WINDOW_ALIASES = {"overlay": "pet", "secondary": "session", "quick": "quickEntry"}


def windows(m: Main) -> list[Row]:
    """Window kinds: every `?win=<kind>` the renderer branches on or the main process opens, plus main."""
    found: dict[str, str] = {"main": m.where("src/main.tsx", m.find("src/main.tsx", "winParam"))}
    for rel in m.sources("src") + m.sources("electron"):
        for i, line in enumerate(m.lines(rel), 1):
            for kind in re.findall(r"\?win=([a-z]+)|winParam === '([a-z]+)'", line):
                name = kind[0] or kind[1]
                found.setdefault(name, m.where(rel, i))
    rows = []
    for name, where in sorted(found.items()):
        alias = WINDOW_ALIASES.get(name, name)
        rows.append(
            Row(
                id=f"desktop.window.{name}",
                label=f"{name} window" + ("" if name == "main" else f" (?win={name})"),
                where=where,
                kind="window",
                area="shell",
                judge="",
                evidence=[alias],
                captures=[(f"window-{name}", name)],
                homes=WINDOW_HOMES.get(name, []),
            )
        )
    return rows


ROUTE_EXTRA_HOMES = {
    "new": ["src/app/chat", "src/app/session"],
    "connections": ["src/app/capabilities/connectors"],
    "capabilities": ["src/app/learning"],
    "artifacts": ["src/app/library"],
    "cron": ["src/app/routines"],
    "agents": ["src/app/agent-settings"],
}
ROUTE_CAPTURE = {"new": "chat"}


def routes(m: Main, locale: Locale) -> list[Row]:
    """Routes: `APP_ROUTES` in routes.ts plus the chat routes in surfaces.tsx.

    A view in `OVERLAY_VIEWS` is kind `overlay`."""
    rel = "src/app/routes.ts"
    text = m.text(rel)
    overlay = set(re.findall(r"'([a-z-]+)'", text.split("export const OVERLAY_VIEWS", 1)[1].split("])", 1)[0]))
    rows = []
    for i, line in enumerate(m.lines(rel), 1):
        r = re.search(r"\{ id: '([a-z-]+)', path: (\w+), view: '([a-z-]+)' \}", line)
        if not r:
            continue
        rid, const, view = r.groups()
        path = re.search(rf"export const {const} = '([^']*)'", text).group(1)
        homes = [h for h in [f"src/app/{rid}"] if (m.desktop / h).exists()] + ROUTE_EXTRA_HOMES.get(rid, [])
        label = locale.get(f"{camel(rid.replace('-', '_'))}.title") or locale.suffix(
            "title", camel(rid.replace("-", "_"))
        )
        rows.append(
            Row(
                id=f"desktop.route.{path}",
                label=label or view,
                where=m.where(rel, i),
                kind="overlay" if view in overlay else "route",
                area=area_of_path(homes[0] + "/") if homes else "shell",
                evidence=[path, rid] if path != "/" else ["/"],
                captures=[("routes", ROUTE_CAPTURE.get(rid, rid))],
                homes=homes,
            )
        )
    srel = "src/app/contrib/surfaces.tsx"
    for i, line in enumerate(m.lines(srel), 1):
        r = re.search(r'path="([^"]+)"', line)
        if r and r.group(1) in (":sessionId", "new", "sessions/:sessionId", "move-to-cloud", "*"):
            p = "/" + r.group(1)
            rows.append(
                Row(
                    id=f"desktop.route.{p}",
                    label={
                        "/:sessionId": "a chat (transcript and composer)",
                        "/*": "unknown path: back to a new chat",
                    }.get(p, f"{p} (redirect)"),
                    where=m.where(srel, i),
                    kind="route",
                    area="conversation" if p in ("/:sessionId", "/new") else "sessions",
                    evidence={"/:sessionId": ["session"], "/sessions/:sessionId": ["sessions"]}.get(p, [p]),
                    captures=[("routes", "session")] if p == "/:sessionId" else [],
                    homes=["src/app/chat", "src/app/session"] if p == "/:sessionId" else [],
                )
            )
    return rows


def main_window_overlays(m: Main, locale: Locale) -> list[Row]:
    """Overlays the main window always mounts (`app/contrib/main-window-overlays.tsx`)."""
    rel = "src/app/contrib/main-window-overlays.tsx"
    text = m.text(rel)
    imports = dict((name, path) for name, path in re.findall(r"import \{ (\w+) \} from '@/([^']+)'", text))
    rows = []
    for i, line in enumerate(m.lines(rel), 1):
        for name in re.findall(r"<([A-Z]\w+)", line):
            if name not in imports:
                continue
            src = "src/" + imports[name]
            rows.append(
                Row(
                    id=f"desktop.overlay.{kebab(name)}",
                    label=re.sub(r"(?<=[a-z])([A-Z])", r" \1", name),
                    where=m.where(rel, i),
                    kind="overlay" if "Dialog" not in name else "dialog",
                    area=area_of_path(src),
                    evidence=[],
                    homes=[src],
                )
            )
    return rows


INVENTORY_ROW = re.compile(r"^\| ([A-Z]\d+(?:\.\d+)?) \| (.*) \|\s*$")


def hand_inventory(tree: Path) -> dict[str, list[tuple[str, list[str]]]]:
    """INVENTORY.md's ids by letter: `D3 -> (title, [paths under src/])`."""
    out: dict[str, list] = collections.defaultdict(list)
    for line in (tree / "contracts/desktop/INVENTORY.md").read_text().split("\n"):
        if r := INVENTORY_ROW.match(line):
            ident, rest = r.groups()
            cells = [c.strip() for c in rest.split(" | ")]
            paths = []
            for code in re.findall(r"`([^`]+)`", cells[-1] if len(cells) > 1 else ""):
                if "/" in code or code.endswith((".tsx", ".ts")):
                    paths += expand_braces(code)
            out[ident[0]].append((ident, cells, paths))
    return out


def expand_braces(path: str) -> list[str]:
    if b := re.search(r"\{([^}]+)\}", path):
        return [x for part in b.group(1).split(",") for x in expand_braces(path[: b.start()] + part + path[b.end() :])]
    return [path.replace("/**", "").replace("**", "").replace("*", "")]


CAPTURE_ROWS = {
    # judge capture (scenario base / capture) -> the hand-inventory id it shows. Judgment, kept here.
    ("dialogs", "command-palette"): "M1",
    ("dialogs", "model-menu"): "M3",
    ("dialogs", "effort-menu"): "M3",
    ("dialogs", "profile-switcher"): "D17",
    ("dialogs", "session-row-menu"): "M6",
    ("dialogs", "agent-row-menu"): "M5",
    ("dialogs", "notifications"): "M9",
    ("dialogs", "session-row-hover"): "C16",
    ("chat-search", "*"): "C16",
    ("composer-at", "*"): "C18",
    ("composer-slash", "*"): "C18",
    ("flow-approval", "*"): "F2",
    ("flow-send", "*"): "F1",
    ("flow-locale", "*"): "F6",
    ("flow-settings", "*"): "F3",
    ("flow-shell", "*"): "F5",
    ("flow-switch-session", "*"): "F4",
    ("first-run", "*"): "F13",
}


def hand_rows(m: Main, tree: Path) -> list[Row]:
    """Dialogs (D ids), renderer menus (M ids), chat states (C ids) and flows (F ids) from INVENTORY.md."""
    inv = hand_inventory(tree)
    rows = []
    spec = {
        "D": ("dialog", "dialog"),
        "M": ("menu-item", "menu"),
        "C": ("scenario", "chat-state"),
        "F": ("scenario", "flow"),
    }
    for letter, (kind, tag) in spec.items():
        for ident, cells, paths in inv.get(letter, []):
            title = cells[0] if letter in "DMCF" else ident
            srcs = ["src/" + p for p in paths]
            existing = [p for p in srcs if (m.desktop / p).exists() or list((m.desktop).glob(p + "*"))]
            where = f"apps/desktop/{existing[0]}:1" if existing else "contracts/desktop/INVENTORY.md"
            captures = [k for k, v in CAPTURE_ROWS.items() if v == ident]
            area = majority_area(existing, area_of_words(title, "conversation" if letter in "CF" else "shell"))
            if letter in "CF":
                area = area_of_words(title, "conversation") if letter == "F" else "conversation"
            rows.append(
                Row(
                    id=f"desktop.{kind}.{tag}.{ident}-{slug(title)[:40]}",
                    label=title.replace("|", "/"),
                    where=where,
                    kind=kind,
                    area=area,
                    captures=captures,
                    homes=existing,
                    flow=letter == "F",
                )
            )
    return rows


def settings_pages(m: Main, locale: Locale) -> list[Row]:
    """Settings pages: `SECTIONS` (as `config:<id>`), the `SettingsView` names, and every subpage table."""
    rows = []
    crel = "src/app/settings/constants.ts"
    sections = []
    clines = m.lines(crel)
    start = m.find(crel, "export const SECTIONS")
    for i in range(start, len(clines)):
        if s := re.match(r"^    id: '([a-z-]+)',", clines[i]):
            label = re.match(r"^    label: '([^']+)'", clines[i + 1])
            sections.append(s.group(1))
            rows.append(
                page_row(
                    m,
                    f"config:{s.group(1)}",
                    label.group(1) if label else s.group(1),
                    m.where(crel, i + 1),
                    "settings",
                    f"config-{s.group(1)}",
                )
            )
    trel = "src/app/settings/types.ts"
    tlines = m.lines(trel)
    t0 = m.find(trel, "export type SettingsView")
    for i in range(t0, t0 + 30):
        if v := re.match(r"^  \| '([a-z-]+)'$", tlines[i - 1]):
            name = v.group(1)
            label = (
                locale.get(f"settings.nav.{camel(name.replace('-', '_'))}")
                or locale.suffix(camel(name.replace("-", "_")), "settings.")
                or name
            )
            rows.append(page_row(m, name, label, m.where(trel, i), "settings", name))
    for rel, base in (
        ("src/app/settings/config-subpages.ts", "config:"),
        ("src/app/settings/other-subpages.ts", ""),
        ("src/app/settings/appearance-subpages.ts", "config:appearance"),
    ):
        section = "appearance" if "appearance" in rel else ""
        for i, line in enumerate(m.lines(rel), 1):
            if s := re.match(r"^  ([a-z-]+|'[a-z-]+'):\s*\[", line):
                section = s.group(1).strip("'")
            if p := re.search(r"\{ id: '([a-z-]+)',\s*labelKey: '(\w+)'", line) or re.match(
                r"^\s*id: '([a-z-]+)',\s*$", line
            ):
                sub = p.group(1)
                key = p.group(2) if p.lastindex and p.lastindex >= 2 else ""
                if not key:
                    nxt = m.lines(rel)[i] if i < len(m.lines(rel)) else ""
                    k = re.search(r"labelKey: '(\w+)'", nxt)
                    key = k.group(1) if k else ""
                view = (base + section) if base == "config:" else (base or section)
                label = locale.suffix(key, "settings.") if key else ""
                cap_view = view.replace("config:", "")
                rows.append(
                    page_row(m, f"{view}.{sub}", label or sub, m.where(rel, i), "settings-pages", f"{cap_view}-{sub}")
                )
    return rows


def page_row(m: Main, ident: str, label: str, where: str, scenario: str, capture: str) -> Row:
    view = ident.split(".")[0]
    files = {
        "config:model": ["src/app/settings/model-settings.tsx", "src/app/settings/delegation"],
        "providers": ["src/app/settings/providers-settings.tsx"],
        "gateway": ["src/app/settings/gateway-settings.tsx"],
        "keys": ["src/app/settings/keys-settings.tsx"],
        "vault": ["src/app/settings/vault-settings.tsx"],
        "notifications": ["src/app/settings/notifications-settings.tsx"],
        "billing": ["src/app/settings/billing"],
        "usage": ["src/app/settings/usage"],
        "system": ["src/app/settings/system"],
        "sessions": ["src/app/settings/sessions-settings.tsx"],
        "backup": ["src/app/settings/backup-settings.tsx"],
        "plugins": ["src/app/settings/plugin-settings.tsx"],
        "about": ["src/app/settings/about-settings.tsx"],
        "web-access": ["src/app/settings/web-access-settings.tsx"],
        "keybinds": ["src/app/settings/keybind-settings.tsx"],
        "config:memory": ["src/app/settings/memory"],
    }.get(view, ["src/app/settings/config-settings.tsx"] if view.startswith("config:") else [])
    return Row(
        id=f"desktop.settings-page.{ident}",
        label=label,
        where=where,
        kind="settings-page",
        area="settings",
        evidence=[view.replace("config:", "")] if "." not in ident else [ident.split(".")[-1]],
        captures=[(scenario, capture)],
        homes=files,
    )


def config_keys(m: Main) -> dict[str, str]:
    """Each config key the settings UI reads or writes, with where it is first named."""
    out: dict[str, str] = {}
    crel = "src/app/settings/constants.ts"
    lines = m.lines(crel)
    start = m.find(crel, "export const SECTIONS")
    for i in range(start, len(lines)):
        for key in re.findall(r"'([a-z_]+(?:\.[a-z0-9_]+)*)'", lines[i]):
            if "_" in key or "." in key or key in ("timezone", "toolsets", "model"):
                out.setdefault(key, m.where(crel, i + 1))
    srel = "src/app/settings/config-subpages.ts"
    for i, line in enumerate(m.lines(srel), 1):
        if "fields:" in line:
            for key in re.findall(r"'([a-z_]+(?:\.[a-z0-9_]+)*)'", line):
                out.setdefault(key, m.where(srel, i))
    for rel in m.sources("src"):
        lines = m.lines(rel)
        for i, line in enumerate(lines, 1):
            if "'config.set'" in line:
                window = " ".join(lines[i - 1 : i + 3])
                if k := re.search(r"key: '([a-z_]+(?:\.[a-z0-9_]+)*)'", window):
                    out.setdefault(k.group(1), m.where(rel, i))
    hrel = "src/types/hermes.ts"
    hl = m.lines(hrel)
    h0 = m.find(hrel, "export interface HermesConfig") - 1
    leaves, _ = flatten_block(hl, h0)
    for path in leaves:
        if re.fullmatch(r"[a-z_]+(\.[a-z0-9_]+)*", path):
            line = (
                h0
                + 1
                + next(
                    (
                        j
                        for j, text in enumerate(hl[h0:])
                        if re.match(rf"\s*{re.escape(path.split('.')[-1])}\??:", text)
                    ),
                    0,
                )
            )
            out.setdefault(path, m.where(hrel, line))
    return out


def settings(m: Main, locale: Locale, seam_files: list[dict]) -> list[Row]:
    """Settings: config keys, the hand-built manifest rows, `localStorage` keys, the main process's files."""
    rows = []
    crel = "src/app/settings/constants.ts"
    cl = m.lines(crel)
    labels, _ = flatten_block(cl, m.find(crel, "export const FIELD_LABELS") - 1)
    section_of: dict[str, str] = {}
    sec = ""
    for line in cl[m.find(crel, "export const SECTIONS") :]:
        if s := re.match(r"^    id: '([a-z-]+)',", line):
            sec = s.group(1)
        for key in re.findall(r"'([a-z_.0-9]+)'", line):
            section_of.setdefault(key, sec)
    for key, where in sorted(config_keys(m).items()):
        camel_key = ".".join(camel(p) for p in key.split("."))
        sec = section_of.get(key, "")
        rows.append(
            Row(
                id=f"desktop.setting.{key}",
                label=labels.get(camel_key, "") or key,
                where=where,
                kind="setting",
                area="settings",
                needs={"@config.set"},
                evidence=[key],
                captures=[("settings", f"config-{sec}")] if sec and sec != "appearance" else [],
            )
        )
    mrel = "src/app/settings/settings-manifest.ts"
    ml = m.lines(mrel)
    m0 = m.find(mrel, "export const SETTINGS_MANIFEST")
    view = ""
    for i in range(m0, len(ml)):
        line = ml[i]
        if line.startswith("}"):
            break
        if v := re.match(r"^  (\w+): \{", line):
            view = v.group(1)
        elif k := re.match(r"^    (\w+): ", line):
            key = k.group(1)
            label = (
                locale.get(f"settings.appearance.{key}Title")
                or locale.suffix(f"{key}Title")
                or locale.suffix(key + "Title", "settings.")
                or re.sub(r"(?<=[a-z])([A-Z])", r" \1", key).lower()
            )
            rows.append(
                Row(
                    id=f"desktop.setting.{view}.{kebab(key)}",
                    label=label,
                    where=m.where(mrel, i + 1),
                    kind="setting",
                    area="settings",
                    evidence=[f"{view}.{kebab(key)}", key],
                )
            )
    seen: dict[str, str] = {}
    for rel in m.sources("src"):
        for i, line in enumerate(m.lines(rel), 1):
            for key in re.findall(r"['`](hermes-desktop-[A-Za-z0-9_.:-]+|hermes\.desktop\.[A-Za-z0-9_.:-]+)", line):
                seen.setdefault(key, m.where(rel, i))
    for key, where in sorted(seen.items()):
        rel = where.split(":")[0].removeprefix("apps/desktop/")
        rows.append(
            Row(
                id=f"desktop.setting.local.{key}",
                label=f"remembered in localStorage: {key}",
                where=where,
                kind="setting",
                area=area_of_path(rel) if area_of_path(rel) != "shell" else area_of_words(key, "shell"),
                evidence=[key, key.rstrip(":.")],
            )
        )
    for f in seam_files:
        if not f["file"].endswith(".json"):
            continue
        rel = Path(f["files"][0]).as_posix().split("/apps/desktop/", 1)[1]
        rows.append(
            Row(
                id=f"desktop.setting.file.{f['file']}",
                label=f"main-process file {f['file']}",
                where=m.where(rel, m.find(rel, f"'{f['file']}'")),
                kind="setting",
                area="main-process",
                evidence=[f["file"]],
            )
        )
    return rows


def commands(m: Main, locale: Locale) -> list[Row]:
    """Palette commands: every `id: '...'` row object in `app/command-palette/` (with its action and label)."""
    rows: dict[str, Row] = {}
    for rel in m.sources("src/app/command-palette"):
        lines = m.lines(rel)
        for i, line in enumerate(lines, 1):
            for ident in re.findall(r"\bid: '([a-z][a-z0-9-]*)'", line):
                around = " ".join(lines[max(0, i - 4) : i + 5])
                label_expr = re.search(r"label: ([^,}]+)", " ".join(lines[i - 1 : i + 5]))
                action = re.search(r"action: '([\w.]+)'", around)
                label = locale.expr(label_expr.group(1)) if label_expr else ""
                rows.setdefault(
                    ident,
                    Row(
                        id=f"desktop.command.{ident}",
                        label=label or ident.replace("-", " "),
                        where=m.where(rel, i),
                        kind="command",
                        area=area_of_words(ident, "shell"),
                        evidence=[ident] + ([action.group(1)] if action else []),
                        captures=[("dialogs", "command-palette")] if False else [],
                    ),
                )
    return [rows[k] for k in sorted(rows)]


def shortcuts(m: Main, locale: Locale) -> list[Row]:
    """Shortcuts: `KEYBIND_ACTIONS` (rebindable, slot generators expanded) and the main process's global shortcuts."""
    rel = "src/lib/keybinds/actions.ts"
    text = m.text(rel)
    rows = []
    counts = {n: int(v) for n, v in re.findall(r"export const (\w+_SLOT_COUNT) = (\d+)", text)}
    for i, line in enumerate(m.lines(rel), 1):
        ids = re.findall(r"\{ id: '([\w.]+)', category: '(\w+)'", line)
        ids += [(a, c) for a, c in re.findall(r"(?:hostAction|historyAction)\('([\w.]+)', '(\w+)'", line)]
        ids += [(a, "navigation") for a in re.findall(r"historyAction\('([\w.]+)', '[^']*'", line)]
        for slot in re.findall(r"`([\w.]+)\.\$\{(?:slot|i \+ 1)\}`", line):
            const = (
                "PROFILE_SLOT_COUNT"
                if slot.startswith("profile")
                else "TAB_SLOT_COUNT"
                if "tab" in slot.lower()
                else "SESSION_SLOT_COUNT"
            )
            ids += [(f"{slot}.{n}", slot.split(".")[0]) for n in range(1, counts.get(const, 9) + 1)]
        for ident, _category in dict.fromkeys(ids):
            label = locale.get(f"keybinds.actions.{ident}") or locale.get(
                f"keybinds.actions.{re.sub(r'.[0-9]+$', '', ident)}"
            )
            rows.append(
                Row(
                    id=f"desktop.shortcut.{ident}",
                    label=label or ident,
                    where=m.where(rel, i),
                    kind="shortcut",
                    area=area_of_words(ident, "shell"),
                    evidence=[ident],
                    judge="property",
                )
            )
    for rel in m.sources("electron"):
        for i, line in enumerate(m.lines(rel), 1):
            if "globalShortcut.register(" in line:
                name = Path(rel).stem
                rows.append(
                    Row(
                        id=f"desktop.shortcut.global.{name}",
                        label=f"system-wide shortcut ({name.replace('-', ' ')})",
                        where=m.where(rel, i),
                        kind="shortcut",
                        area="shell",
                        evidence=["globalShortcut"],
                        judge="e2e",
                    )
                )
    uniq: dict[str, Row] = {}
    for r in rows:
        uniq.setdefault(r.id, r)
    return [uniq[k] for k in sorted(uniq)]


def slash(m: Main, tree_slash: dict[str, dict]) -> list[Row]:
    """Slash commands the desktop offers: `DESKTOP_COMMAND_SPECS` and the registry rows marked offered (`null`)."""
    rel = "src/lib/desktop-slash-commands.ts"
    lines = m.lines(rel)
    s0 = m.find(rel, "const DESKTOP_COMMAND_SPECS")
    rows: dict[str, Row] = {}
    for i in range(s0, len(lines)):
        if lines[i].startswith("]"):
            break
        if n := re.search(r"name: '(/[\w-]+)'", lines[i]):
            block = " ".join(lines[i - 1 : i + 6])
            desc = re.search(r"description: '((?:[^'\\]|\\.)*)'", block)
            rpc = re.search(r"surface: rpc\('([\w.]+)'", block)
            surface = re.search(r"surface: (\w+)\(", block)
            name = n.group(1)
            rows[name] = Row(
                id=f"desktop.slash.{name[1:]}",
                label=f"{name}: {desc.group(1)}" if desc else name,
                where=m.where(rel, i + 1),
                kind="slash",
                area=area_of_words(name, "conversation"),
                needs={f"@{rpc.group(1)}"}
                if rpc
                else ({"@slash.exec"} if surface and surface.group(1) == "exec" else set()),
                evidence=[name[1:]],
                judge="e2e",
            )
    reg_rel = "src/lib/desktop-slash-registry.json"
    reg = json.loads(m.text(reg_rel))
    for i, line in enumerate(m.lines(reg_rel), 1):
        if r := re.match(r'^  "(/[\w-]+)": null', line):
            name = r.group(1)
            rows.setdefault(
                name,
                Row(
                    id=f"desktop.slash.{name[1:]}",
                    label=f"{name} (runs on the backend)",
                    where=m.where(reg_rel, i),
                    kind="slash",
                    area=area_of_words(name, "conversation"),
                    needs={"@slash.exec"},
                    evidence=[name[1:]],
                    judge="e2e",
                ),
            )
    del reg
    for name, row in rows.items():
        t = tree_slash.get(name[1:])
        row.evidence = [f"slash:{name[1:]}"] if t else []
    return [rows[k] for k in sorted(rows)]


def menu_items(m: Main, locale: Locale) -> list[Row]:
    """Menu items: the Electron application menu, the tray menu, and the renderer's context-menu table."""
    rows = []
    rel = "electron/main.ts"
    lines = m.lines(rel)
    start = m.find(rel, "function buildApplicationMenu")
    menu = "app"
    for i in range(start, len(lines)):
        line = lines[i]
        if line.startswith("}"):
            break
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        lab = re.search(r"label: (?:'([^']+)'|`([^`]+)`|(APP_NAME))", line)
        if lab and ("submenu:" in nxt or ("submenu:" in line and "[" not in line.split("submenu:")[1][:2])):
            menu = lab.group(1) or "app"
            if "role: 'help'" in nxt or "role: 'help'" in line:
                pass
            continue
        if lab and "submenu" in nxt and "role" in nxt:
            menu = lab.group(1) or menu
            continue
        for kind, name in re.findall(r"(label|role): (?:'([^']+)'|`[^`]+`)", line):
            if not name or name in ("File", "Edit", "View", "Help", "Window"):
                if name:
                    menu = name
                continue
            rows.append(
                Row(
                    id=f"desktop.menu-item.app.{slug(menu)}.{slug(name)}",
                    label=f"{menu} \u203a {name}" + (" (role)" if kind == "role" else ""),
                    where=m.where(rel, i + 1),
                    kind="menu-item",
                    area="shell",
                    evidence=[name],
                    judge="e2e",
                )
            )
    trel = "electron/minimize-to-tray.ts"
    for i, line in enumerate(m.lines(trel), 1):
        for name in re.findall(r"label: '([^']+)'", line):
            rows.append(
                Row(
                    id=f"desktop.menu-item.tray.{slug(name)}",
                    label=f"Tray \u203a {name}",
                    where=m.where(trel, i),
                    kind="menu-item",
                    area="shell",
                    evidence=[name],
                    judge="e2e",
                )
            )
    erel = "src/i18n/en.ts"
    for path in sorted(p for p in locale.flat if p.startswith("contextMenu.")):
        key = path.split(".")[-1]
        rows.append(
            Row(
                id=f"desktop.menu-item.context.{'.'.join(path.split('.')[1:])}",
                label=f"Context menu \u203a {locale.get(path)}",
                where=m.where(erel, m.find(erel, f"{key}:", 1)),
                kind="menu-item",
                area="shell",
                evidence=[locale.get(path), key],
                judge="e2e",
            )
        )
    uniq: dict[str, Row] = {}
    for r in rows:
        uniq.setdefault(r.id, r)
    return [uniq[k] for k in sorted(uniq)]


def preload_members(m: Main) -> list[tuple[str, int, list[str]]]:
    """`window.hermesDesktop` members from preload.ts: (name, line, channels it reaches)."""
    rel = "electron/preload.ts"
    lines = m.lines(rel)
    start = m.find(rel, "exposeInMainWorld('hermesDesktop'")
    out: list[tuple[str, int, list[str]]] = []
    for i in range(start, len(lines)):
        line = lines[i]
        if line.startswith("})"):
            break
        if mem := re.match(r"^  ([a-zA-Z][a-zA-Z0-9]*)\s*[:(]", line):
            out.append((mem.group(1), i + 1, []))
        if out:
            out[-1][2].extend(c for _, c in seam.IPC_CALL.findall(line))
            out[-1][2].extend(re.findall(r"'(hermes:[\w:.-]+)'", line))
    return [(n, ln, sorted(set(ch))) for n, ln, ch in out]


def ipc_rows(m: Main, renderer: dict[str, str], tree_channels: set[str]) -> list[Row]:
    """IPC: one row per `window.hermesDesktop` member; area from the renderer files that use it."""
    members = preload_members(m)
    names = {n for n, _, _ in members}
    users: dict[str, set[str]] = collections.defaultdict(set)
    for path, text in renderer.items():
        rel = path.split("/apps/desktop/", 1)[1]
        for name in seam.BRIDGE_USE.findall(text) + [n for n in seam.BRIDGE_ALIAS_USE.findall(text) if n in names]:
            users[name].add(rel)
    rows = []
    for name, line, channels in members:
        files = sorted(users.get(name, ()))
        counterpart = sorted(c for c in tree_channels if ipc_match(name, channels, c))
        rows.append(
            Row(
                id=f"desktop.ipc.{name}",
                label=f"window.hermesDesktop.{name}" + (f" ({len(channels)} channels)" if len(channels) > 1 else ""),
                where=m.where("electron/preload.ts", line),
                kind="ipc",
                area=majority_area(files, "main-process") if files else "main-process",
                evidence=[f"ipc:{c}" for c in counterpart],
                judge="e2e",
                homes=files,
            )
        )
    return rows


def tokens(name: str) -> frozenset[str]:
    """Words of a channel or member name: `hermes:git:worktreeList` -> {git, worktree, list}."""
    name = re.sub(r"(?<=[a-z0-9])([A-Z])", r" \1", name.removeprefix("hermes:"))
    words = {w.lower() for w in re.split(r"[\s:._-]+", name) if w}
    return frozenset(w[:-1] if w.endswith("s") and len(w) > 3 and not w.endswith(("ss", "us")) else w for w in words)


def ipc_match(member: str, channels: list[str], new_channel: str) -> bool:
    """A member has a counterpart when a channel's words equal a new channel's, or the member is the new namespace."""
    new = tokens(new_channel)
    if any(tokens(c) == new for c in channels):
        return True
    return tokens(member) == tokens(new_channel.split(".")[0]) and "." in new_channel


def extensions(m: Main) -> list[Row]:
    """Plugin contribution areas (`*_AREA = '...'`, `*_AREAS = {...}`) and each built-in plugin's contributions."""
    rows = []
    for rel in m.sources("src"):
        lines = m.lines(rel)
        for i, line in enumerate(lines, 1):
            if a := re.match(r"^export const (\w+_AREA) = '([\w.]+)'", line):
                rows.append(area_row(m, a.group(2), a.group(1), rel, i))
            if a := re.match(r"^export const (\w+_AREAS) = \{(.*)$", line):
                body = a.group(2)
                j = i
                while "}" not in body and j < len(lines):
                    body += lines[j]
                    j += 1
                for key, value in re.findall(r"(\w+): '([\w.]+)'", body):
                    rows.append(area_row(m, value, f"{a.group(1)}.{key}", rel, i))
    for plugin in sorted(p.name for p in (m.desktop / "src/plugins").iterdir() if p.is_dir()):
        for rel in m.sources(f"src/plugins/{plugin}"):
            if not re.search(r"plugin\.(tsx?|js|runtime\.js)$", rel):
                continue
            lines = m.lines(rel)
            for i, line in enumerate(lines, 1):
                if a := re.search(r"\barea: ([\w.']+)", line):
                    block = " ".join(lines[max(0, i - 6) : i + 3])
                    ids = re.findall(r"\bid: '([\w.-]+)'", block)
                    ident = ids[-1] if ids else f"line{i}"
                    area_name = a.group(1).strip("'")
                    rows.append(
                        Row(
                            id=f"desktop.extension.plugin.{plugin}.{slug(ident)}",
                            label=f"{plugin} plugin: {ident} in {area_name}",
                            where=m.where(rel, i),
                            kind="extension",
                            area=area_of_path(rel),
                            evidence=[ident],
                            judge="e2e",
                            homes=[f"src/plugins/{plugin}"],
                        )
                    )
                if "registerSettingsPage" in line:
                    rows.append(
                        Row(
                            id=f"desktop.extension.plugin.{plugin}.settings-page",
                            label=f"{plugin} plugin: a settings page",
                            where=m.where(rel, i),
                            kind="extension",
                            area=area_of_path(rel),
                            evidence=["registerSettingsPage"],
                            judge="e2e",
                        )
                    )
    uniq: dict[str, Row] = {}
    for r in rows:
        uniq.setdefault(r.id, r)
    return [uniq[k] for k in sorted(uniq)]


def area_row(m: Main, value: str, const: str, rel: str, line: int) -> Row:
    return Row(
        id=f"desktop.extension.area.{value}",
        label=f"plugin contribution area `{value}` ({const})",
        where=m.where(rel, line),
        kind="extension",
        area=area_of_path(rel) if area_of_path(rel) != "shell" else area_of_words(value, "shell"),
        evidence=[value],
        judge="e2e",
    )


# ── Libraries ──────────────────────────────────────────────────────────────────────────────────────

IMPORT = re.compile(r"import\s+(type\s+)?([\s\S]*?)\s+from\s+['\"]([^'\"]+)['\"]")
DYNAMIC = re.compile(r"(?:import|require)\(\s*['\"]([^'\"]+)['\"]\s*\)")
CSS_IMPORT = re.compile(r"@(?:import|plugin|source)\s+['\"]([^'\"]+)['\"]")
# One row per package, not per symbol: frameworks and icon sets, whose symbols are not jobs.
WHOLE_PACKAGES = {
    "react",
    "react-dom",
    "nanostores",
    "@nanostores/react",
    "@hermes/shared",
    "@tanstack/react-query",
    "lucide-react",
    "@tabler/icons-react",
    "pixelarticons",
    "@icons-pack/react-simple-icons",
    "class-variance-authority",
    "clsx",
    "tailwind-merge",
    "react-router",
    "radix-ui",
}


def package_of(spec: str) -> str:
    return "/".join(spec.split("/")[:2]) if spec.startswith("@") else spec.split("/")[0]


def library_usage(m: Main) -> tuple[dict, dict, dict]:
    """Per runtime dependency: files that import it (static, dynamic, CSS), and the symbols imported."""
    deps = json.loads(m.text("package.json"))["dependencies"]
    files: dict[str, set[str]] = collections.defaultdict(set)
    symbols: dict[str, dict[str, str]] = collections.defaultdict(dict)
    paths = m.sources("src") + m.sources("electron")
    paths += sorted(
        p.relative_to(m.desktop).as_posix()
        for p in (m.desktop / "src").rglob("*.css")
        if "node_modules" not in p.as_posix()
    )
    paths += ["vite.config.ts"]
    for rel in paths:
        text = m.text(rel)
        for im in IMPORT.finditer(text):
            pkg = package_of(im.group(3))
            if pkg not in deps:
                continue
            files[pkg].add(rel)
            line = text.count("\n", 0, im.start()) + 1
            if im.group(1):
                continue
            body = im.group(2)
            named = re.findall(r"\{([^}]*)\}", body)
            for n in named[0].split(",") if named else []:
                n = n.strip()
                if n and not n.startswith("type "):
                    symbols[pkg].setdefault(f"{im.group(3)}:{n.split(' as ')[0].strip()}", m.where(rel, line))
            if re.match(r"^\*\s+as\s+\w+", body):
                symbols[pkg].setdefault(f"{im.group(3)}:*", m.where(rel, line))
            elif re.match(r"^[A-Za-z_$][\w$]*", body):
                symbols[pkg].setdefault(f"{im.group(3)}:default", m.where(rel, line))
        for rx in (DYNAMIC, CSS_IMPORT):
            for im in rx.finditer(text):
                pkg = package_of(im.group(1))
                if pkg in deps:
                    files[pkg].add(rel)
                    line = text.count("\n", 0, im.start()) + 1
                    kind = "css" if rx is CSS_IMPORT else "lazy"
                    symbols[pkg].setdefault(f"{im.group(1)}:({kind})", m.where(rel, line))
    return deps, files, symbols


def library_job(pkg: str, files: set[str]) -> str:
    """One phrase from where the package is imported: the most common directory of its importers."""
    if not files:
        return "not imported by any source file (build tooling or unused)"
    dirs = collections.Counter(str(Path(f).parent).removeprefix("src/") for f in files)
    top = min(dirs, key=lambda d: (-dirs[d], d))
    more = f" and {len(dirs) - 1} more dirs" if len(dirs) > 1 else ""
    return f"used in {top}{more}"


def libraries(m: Main) -> tuple[list[Row], list[list[str]]]:
    deps, files, symbols = library_usage(m)
    rows: list[Row] = []
    table = []
    for pkg in sorted(deps):
        fs = sorted(files.get(pkg, ()))
        syms = symbols.get(pkg, {})
        table.append([pkg, deps[pkg], str(len(fs)), str(len(syms)), library_job(pkg, set(fs))])
        area = majority_area(fs, "shell")
        if pkg in WHOLE_PACKAGES or not syms:
            first = next(iter(sorted(syms.values())), f"apps/desktop/package.json:{m.find('package.json', f'"{pkg}"')}")
            rows.append(
                Row(
                    id=f"desktop.library.{pkg}",
                    label=f"{pkg}: {len(syms)} symbols in {len(fs)} files",
                    where=first,
                    kind="library",
                    area=area,
                    evidence=[f"lib:{pkg}"],
                    judge="property",
                )
            )
            continue
        for sym in sorted(syms):
            spec, name = sym.rsplit(":", 1)
            rows.append(
                Row(
                    id=f"desktop.library.{spec}.{name}",
                    label=f"{spec}: {name}",
                    where=syms[sym],
                    kind="library",
                    area=area_of_path(syms[sym].removeprefix("apps/desktop/").split(":")[0]),
                    evidence=[f"lib:{pkg}"],
                    judge="property",
                )
            )
    rows += library_details(m)
    return rows, table


def library_details(m: Main) -> list[Row]:
    """What the app asks of the rendering libraries: shiki themes, KaTeX options, rich fences, virtual lists."""
    rows = []
    rel = "src/components/chat/shiki-config.ts"
    for i, line in enumerate(m.lines(rel), 1):
        if t := re.search(r"export const SHIKI_THEME = \{(.*)\}", line):
            for mode, theme in re.findall(r"(\w+): '([\w-]+)'", t.group(1)):
                rows.append(lib_row(m, f"shiki.theme.{mode}", f"shiki theme ({mode}): {theme}", rel, i, "shiki"))
    rel = "src/components/chat/shiki-block.tsx"
    if (m.desktop / rel).exists() and "bundledLanguages" in m.text(rel):
        i = m.find(rel, "loadLanguage")
        rows.append(
            lib_row(m, "shiki.languages", "shiki: every bundled language, loaded on first use", rel, i, "shiki")
        )
    for rel in m.sources("src"):
        lines = m.lines(rel)
        for i, line in enumerate(lines, 1):
            if "renderToString(" in line and "katex" in (line + " ".join(lines[i - 3 : i])).lower():
                opts = " ".join(lines[i - 1 : i + 6])
                for key in sorted(set(re.findall(r"\b(displayMode|output|strict|throwOnError|trust|macros)\b", opts))):
                    rows.append(lib_row(m, f"katex.option.{key}", f"KaTeX option {key}", rel, i, "katex"))
            if "useVirtualizer(" in line:
                rows.append(
                    lib_row(
                        m,
                        f"virtual.{Path(rel).stem}",
                        f"virtualized list in {Path(rel).stem}",
                        rel,
                        i,
                        "@tanstack/react-virtual",
                    )
                )
    rel = "src/components/assistant-ui/embeds/registry.tsx"
    for i, line in enumerate(m.lines(rel), 1):
        if f := re.match(r"^\s+(\w+): lazy\(\(\) => import\('([^']+)'\)\)", line):
            rows.append(lib_row(m, f"fence.{f.group(1)}", f"rich code fence ```{f.group(1)}", rel, i, f.group(1)))
    uniq: dict[str, Row] = {}
    for r in rows:
        uniq.setdefault(r.id, r)
    return [uniq[k] for k in sorted(uniq)]


def lib_row(m: Main, ident: str, label: str, rel: str, line: int, pkg: str) -> Row:
    return Row(
        id=f"desktop.library.{ident}",
        label=label,
        where=m.where(rel, line),
        kind="library",
        area="conversation" if pkg in ("shiki", "katex", "mermaid", "svg", "listing") else area_of_path(rel),
        evidence=[f"lib:{pkg}"],
        judge="screenshot" if pkg in ("shiki", "katex") else "property",
    )


# ── Scenarios: main's Playwright test titles ───────────────────────────────────────────────────────

TEST_TITLE = re.compile(r"\btest(?:\.(?:skip|only|fixme|fail|slow))?\(\s*(['\"`])((?:(?!\1).)*)\1")


def scenarios(m: Main) -> list[Row]:
    rows = []
    for spec in sorted((m.desktop / "e2e").rglob("*.spec.ts")):
        rel = spec.relative_to(m.desktop).as_posix()
        stem = spec.name.removesuffix(".spec.ts")
        seen: collections.Counter = collections.Counter()
        for i, line in enumerate(m.lines(rel), 1):
            for _, title in TEST_TITLE.findall(line):
                seen[title] += 1
                n = f"-{seen[title]}" if seen[title] > 1 else ""
                rows.append(
                    Row(
                        id=f"desktop.scenario.{stem}.{slug(title)[:60]}{n}",
                        label=f"{stem}: {title}",
                        where=m.where(rel, i),
                        kind="scenario",
                        area=area_of_words(stem + " " + title, "conversation"),
                        judge="e2e",
                        evidence=[title, stem],
                        flow=True,
                        homes=[rel],
                    )
                )
    return rows


# ── Operations and groups ──────────────────────────────────────────────────────────────────────────


@dataclass
class Op:
    op: str
    kind: str
    files: list[str]
    sites: int
    group: str = ""
    new: str = ""


def rel_desktop(path: str) -> str:
    for marker in ("/apps/desktop/", "/apps/shared/"):
        if marker in path:
            prefix = "" if marker == "/apps/desktop/" else "shared/"
            return prefix + path.split(marker, 1)[1]
    return path


def operations(seam_doc: dict, members: list[tuple[str, int, list[str]]]) -> list[Op]:
    """Every backend operation main's desktop names (seam.json), plus IPC channels from preload."""
    ops: list[Op] = []
    kinds = {"method": "rpc", "canonical": "rpc", "server_request": "server-request", "event": "event"}
    seen = set()
    for key, kind in kinds.items():
        for row in seam_doc["rpc"][key]:
            if row["sites"] and (kind, row["name"]) not in seen:
                seen.add((kind, row["name"]))
                ops.append(
                    Op(row["name"], kind, sorted({rel_desktop(f) for f in row["files"]}), sum(row["sites"].values()))
                )
    for route in seam_doc["rest"]:
        if route["sites"]:
            for method in route["methods"]:
                ops.append(
                    Op(
                        f"{method} {route['path']}",
                        "rest",
                        sorted({rel_desktop(f) for f in route["files"]}),
                        sum(route["sites"].values()),
                    )
                )
    for route in seam_doc["rest_unmatched"]:
        path = re.sub(r"[ $].*$", "", route["path"]).rstrip("/") or route["path"]
        if not re.fullmatch(r"/api/[\w./{}-]*", path) or any(o.op == f"* {path}" for o in ops):
            continue
        ops.append(
            Op(f"* {path}", "rest", sorted({rel_desktop(f) for f in route["files"]}), sum(route["sites"].values()))
        )
    member_of = {c: n for n, _, chans in members for c in chans}
    for ch in seam_doc["ipc"]["channels"]:
        ops.append(
            Op(
                ch["channel"],
                "ipc",
                ["electron/preload.ts"],
                ch["preload_sites"],
                group=member_of.get(ch["channel"], ""),
            )
        )
    return sorted(ops, key=lambda o: (o.kind, o.op))


def singular(word: str) -> str:
    word = word.lower().replace("_", "-")
    return word[:-1] if word.endswith("s") and len(word) > 3 and not word.endswith(("ss", "us", "is")) else word


def mechanical_group(op: Op) -> str:
    """Step 1 and 2 of grouping: the namespace prefix of a method or event, the first REST path segment,
    the IPC channel's namespace (or the preload member that reaches it)."""
    if op.kind in ("rpc", "event", "server-request"):
        return singular(op.op.split(".")[0])
    if op.kind == "rest":
        parts = op.op.split(" ", 1)[1].split("/")
        return singular(parts[2]) if len(parts) > 2 and parts[2] else "root"
    parts = op.op.split(":")
    if len(parts) >= 3:
        return "main." + singular(kebab(parts[1]))
    if op.group:
        return "main." + singular(kebab(op.group))
    return "main." + singular(kebab(parts[-1]).split("-")[0])


# Directories that host many features: a namespace living there is not merged by directory.
MULTI_FEATURE_DIRS = {
    "settings",
    "chat",
    "session",
    "shell",
    "contrib",
    "redesign",
    "hooks",
    "right-sidebar",
    "overlays",
}


def feature_dir(path: str) -> str:
    if f := re.match(r"src/(app|plugins)/([\w-]+)/", path):
        return f.group(2)
    return ""


def directory_merges(ops: list[Op]) -> dict[str, str]:
    """Step 3: merge namespaces whose call sites (>= 75 % of their files) live in one feature directory."""
    files: dict[str, list[str]] = collections.defaultdict(list)
    for o in ops:
        if o.kind != "ipc":
            files[o.group].extend(o.files)
    home: dict[str, str] = {}
    for g, fs in files.items():
        dirs = collections.Counter(feature_dir(f) for f in fs)
        top, n = min(dirs.items(), key=lambda kv: (-kv[1], kv[0]))
        if top and top not in MULTI_FEATURE_DIRS and n / len(fs) >= 0.75:
            home[g] = top
    by_dir = collections.defaultdict(list)
    for g, d in home.items():
        by_dir[d].append(g)
    return {g: d for d, gs in by_dir.items() if len(gs) > 1 for g in gs}


def read_tsv(path: Path) -> list[list[str]]:
    out = []
    for line in path.read_text().split("\n")[1:]:
        if line.strip() and not line.startswith("#"):
            out.append(line.split("\t"))
    return out


def apply_groups(ops: list[Op], groups_tsv: Path) -> dict[str, str]:
    """Group every operation: mechanical, then directory merges, then groups.tsv (the judgment merges).

    A groups.tsv pattern is either `group:<mechanical group>` (moves the whole namespace) or
    `<kind>:<op glob>` (moves single operations). Returns group -> label."""
    for o in ops:
        o.group = mechanical_group(o)
    merges = directory_merges(ops)
    for o in ops:
        o.group = merges.get(o.group, o.group)
    labels: dict[str, str] = {}
    rules = read_tsv(groups_tsv)
    for o in ops:
        mech = o.group
        for pattern, group, *label in rules:
            if pattern.startswith("group:"):
                hit = fnmatch.fnmatchcase(mech, pattern[6:])
            else:
                kind, _, glob = pattern.partition(":")
                hit = (kind in ("*", o.kind)) and fnmatch.fnmatchcase(o.op, glob)
            if hit:
                o.group = group
                if label and label[0].strip() and label[0] != "-":
                    labels[group] = label[0].strip()
    return labels


def apply_wire(ops: list[Op], wire_tsv: Path, new: dict) -> None:
    """The `new` counterpart: wire-map.tsv (meaning-matches) first, then the same name on this tree's wire."""
    mapping = read_tsv(wire_tsv)
    methods = set(new["methods"])
    events = set(new["events"])
    channels = {c["channel"] for c in new["channels"]}
    for o in ops:
        for main_op, new_op, *_ in mapping:
            if fnmatch.fnmatchcase(o.op, main_op):
                o.new = new_op
                break
        else:
            if (o.kind in ("rpc", "server-request") and o.op in methods) or (o.kind == "event" and o.op in events):
                o.new = o.op
            elif o.kind == "ipc":
                hit = sorted(c for c in channels if tokens(o.op) == tokens(c))
                o.new = hit[0] if hit else ""


def feature_rows(ops: list[Op], labels: dict[str, str], m: Main, calls: set[str]) -> list[Row]:
    """One `feature` row per backend operation group (IPC groups are the `ipc` rows' business)."""
    by_group: dict[str, list[Op]] = collections.defaultdict(list)
    for o in ops:
        if o.kind != "ipc":
            by_group[o.group].append(o)
    rows = []
    for group in sorted(by_group):
        members = sorted(by_group[group], key=lambda o: (-o.sites, o.op))
        files = sorted({f for o in members for f in o.files if not f.startswith("shared/")})
        top = members[0]
        where = first_site(m, top)
        names = ", ".join(o.op for o in members[:4]) + (f", +{len(members) - 4}" if len(members) > 4 else "")
        rows.append(
            Row(
                id=f"desktop.feature.{group}",
                label=(labels.get(group) or group.replace("-", " ")) + f" ({len(members)} ops: {names})",
                where=where,
                kind="feature",
                area=majority_area(files, "shell"),
                needs={group},
                judge="e2e",
                evidence=sorted({f"call:{o.new}" for o in members if o.new}),
                flow=False,
            )
        )
    return rows


def first_site(m: Main, op: Op) -> str:
    literal = op.op.split(" ", 1)[1] if op.kind == "rest" else op.op
    literal = literal.split("{")[0].rstrip("/")
    for rel in op.files:
        if rel.startswith("shared/"):
            continue
        try:
            return m.where(rel, m.find(rel, literal, 1))
        except OSError:
            continue
    return "apps/shared/src/gateway-contract.openrpc.json:1"


def resolve_needs(rows: list[Row], ops: list[Op]) -> None:
    """`needs`: `@op` markers become that op's group; `homes` (files or dirs) add the groups called there."""
    group_of = {o.op: o.group for o in ops if o.kind != "ipc"}
    by_file: dict[str, set[str]] = collections.defaultdict(set)
    for o in ops:
        if o.kind != "ipc":
            for f in o.files:
                by_file[f].add(o.group)
    for row in rows:
        needs = set()
        for n in row.needs:
            needs.add(group_of.get(n[1:], "") if n.startswith("@") else n)
        for home in row.homes:
            home = home.rstrip("/")
            for f, groups in by_file.items():
                if f == home or f.startswith(home + "/"):
                    needs |= groups
        row.needs = {n for n in needs if n}


# ── This tree: evidence for `built`, the judge log for `proven` ────────────────────────────────────

LITERAL = re.compile(r"""['"`]([^'"`\n]{1,200})['"`]""")


def tree_literals(tree: Path) -> set[str]:
    """Every quoted literal in this tree's desktop app source (renderer, main, preload, ipc), tests and the
    judge harness's fake backend left out."""
    out: set[str] = set()
    app = tree / "apps/desktop"
    for sub in ("src", "main", "preload", "ipc"):
        for f in seam.source_files(app / sub):
            rel = f.as_posix()
            if "/src/judge/" in rel or "/src/tests/" in rel:
                continue
            out.update(LITERAL.findall(f.read_text(errors="replace")))
    return out


def tree_slash(tree: Path) -> dict[str, dict]:
    """Commands this tree's composer offers: in the registry, with no `desktop` mark, not gateway-only."""
    doc = json.loads((tree / "src/hermes/slash/commands.json").read_text())
    out = {}
    for row in doc["commands"]:
        if isinstance(row.get("desktop"), str) or row.get("surfaces") == "gateway":
            continue
        for name in [row["name"], *row.get("aliases", [])]:
            out[name] = row
    return out


def tree_libraries(tree: Path) -> set[str]:
    out = set()
    for pj in sorted((tree / "apps").glob("*/package.json")) + sorted((tree / "apps/desktop").glob("*/package.json")):
        doc = json.loads(pj.read_text())
        out |= set(doc.get("dependencies", {})) | set(doc.get("devDependencies", {}))
    return out


def built(row: Row, literals: set[str], libs: set[str], channels: set[str]) -> bool:
    """`built`: this tree holds the row's evidence: a literal its source names (route, key, id, label),
    an IPC counterpart, a library in its package.json, a slash command its composer offers, or (for a
    feature) a counterpart method the renderer calls."""
    for e in row.evidence:
        if e.startswith("lib:"):
            if e[4:] in libs:
                return True
        elif e.startswith("ipc:"):
            if e[4:] in channels:
                return True
        elif e.startswith("slash:"):
            return True
        elif e.startswith("call:"):
            if e[5:] in literals:
                return True
        elif row.kind == "scenario":
            continue
        elif e and e in literals:
            return True
    return False


def newest_judge_log(roots: list[Path]) -> Path | None:
    """The newest judge log that covers the whole capture set (at least 200 compared captures)."""
    logs = []
    for root in roots:
        logs += list(root.glob("desktop-ui/r3c/judge-*.log")) + list(root.glob("desktop-ui*/judge/*.log"))
    full = [p for p in logs if p.read_text(errors="replace").count("structure:") >= 200]
    return max(full, key=lambda p: (p.stat().st_mtime, p.as_posix())) if full else None


def judge_results(log: Path | None) -> dict[str, bool]:
    out = {}
    if log:
        for scenario, capture, verdict in re.findall(
            r"^([\w-]+)/([\w-]+): structure: (equal|differs)", log.read_text(), re.M
        ):
            out[f"{scenario}/{capture}"] = verdict == "equal"
    return out


def captured(row: Row, index: list[dict]) -> list[str]:
    """The judge's capture ids for a row: (scenario base, capture) pairs, base = scenario without the shell."""
    ids = []
    for c in index:
        base = re.sub(r"-(classic|portal)$", "", c["scenario"])
        for want_base, want in row.captures:
            if base == want_base and (want == "*" or c["capture"] == want):
                ids.append(f"{c['scenario']}/{c['capture']}")
    return sorted(set(ids))


def e2e_names(tree: Path) -> str:
    text = []
    for d in ("apps/desktop/src/tests/e2e", "apps/desktop/tests/e2e"):
        for f in sorted((tree / d).rglob("*.ts")):
            text.append(f.read_text(errors="replace"))
    return "\n".join(text)


def judge_rows(
    rows: list[Row],
    index: list[dict],
    results: dict[str, bool],
    earlier: dict[str, bool],
    literals,
    libs,
    channels,
    e2e: str,
) -> None:
    """State and judge per row: `proven` only when every capture of the row is structure-equal in the
    judge log (and, for a flow, an e2e test here names it); `built` on evidence (one piece of it: the
    row's captures were all structure-equal in an earlier full run of this tree's own history, `earlier`);
    else `absent`."""
    for row in rows:
        caps = captured(row, index)
        if caps:
            bases = sorted({re.sub(r"-(classic|portal)/", "/", c) for c in caps})
            row.judge = "screenshot:" + ",".join(bases[:3]) + (",..." if len(bases) > 3 else "")
        elif not row.judge:
            row.judge = "property" if row.kind in ("route", "shortcut", "setting", "library") else "e2e"
        ran = [c for c in caps if c in results]
        equal = bool(ran) and len(ran) == len(caps) and all(results[c] for c in ran)
        named = not row.flow or any(e and e in e2e for e in row.evidence)
        # A setting is something the user changes: its page's screenshot shows the control, it does not
        # show the value reaching config. Until an e2e or property judge writes it, a setting stays `built`.
        shown_only = row.kind == "setting"
        if equal and named and not shown_only:
            row.state, row.tests = "proven", ran
        elif built(row, literals, libs, channels) or equal or (caps and all(earlier.get(c) for c in caps)):
            row.state = "built"
        else:
            row.state = "absent"


# ── Main's own e2e: a scenario proven by main's Playwright test and the rewrite's port ──────────────


def read_tsv_dicts(path: Path) -> list[dict[str, str]]:
    lines = [line.split("\t") for line in path.read_text().splitlines() if line.strip()]
    return [dict(zip(lines[0], cells, strict=False)) for cells in lines[1:]] if lines else []


def stem_of(spec: str) -> str:
    """`core/boot-lifecycle.spec.ts` -> `boot-lifecycle` (scenario rows key on the file name's stem)."""
    return Path(spec).name.removesuffix(".spec.ts")


def title_pattern(title: str) -> re.Pattern:
    """A `test(...)` title as written, `${...}` parts matching any expansion (Playwright reports the
    expanded titles)."""
    return re.compile("^" + ".+?".join(re.escape(p) for p in re.split(r"\$\{[^}]*\}", title)) + "$")


def rewrite_e2e_failures(log: Path) -> set[str]:
    """The tests a finished run of this tree's renderer e2e (`bun test`) failed: its `(fail)` lines.
    Refuses a log that is not a finished run (no `Ran N tests` line): an absent failure means nothing
    there."""
    text = log.read_text(errors="replace")
    if not re.search(r"^Ran \d+ tests? across", text, re.M):
        raise SystemExit(f"{log}: not a finished renderer e2e run (no 'Ran N tests' line)")
    return {m.strip() for m in re.findall(r"^\(fail\) (.*?)(?: \[[\d.]+m?s\])?$", text, re.M)}


def prove_by_main_e2e(rows: list[Row], main_results: Path, mapping: Path, log: Path, e2e: str) -> None:
    """A `scenario` row (a `test(...)` of `main`'s Playwright suite) becomes `proven`, judge
    `e2e:<rewrite test>`, when `main`'s test passed on `main` (every expansion of its title in
    `main_results`, at least one) AND the rewrite test `mapping` names for it passed in `log`: it exists
    in this tree's e2e sources (its title without the shell prefix is there) and the run has no `(fail)`
    line for it. A mapping line naming no scenario row, or a rewrite test this tree does not have, is an
    error (the map went stale)."""
    results = read_tsv_dicts(main_results)
    failed = rewrite_e2e_failures(log)
    playwright = [r for r in rows if r.kind == "scenario" and r.homes and r.homes[0].startswith("e2e/")]
    scenarios_by_key = {(r.evidence[1], r.evidence[0]): r for r in playwright}
    for entry in read_tsv_dicts(mapping):
        spec, title, port = stem_of(entry["spec"]), entry["main_title"], entry["rewrite_test"]
        row = scenarios_by_key.get((spec, title))
        if row is None:
            raise SystemExit(f"{mapping}: no scenario row for {spec}: {title}")
        if not port:
            continue
        if re.sub(r"^(portal|classic): ", "", port) not in e2e:
            raise SystemExit(f"{mapping}: this tree has no e2e test {port!r}")
        pattern = title_pattern(title)
        ran = [r["result"] for r in results if stem_of(r["spec"]) == spec and pattern.match(r["title"])]
        if ran and all(result == "pass" for result in ran) and port not in failed:
            row.state, row.judge = "proven", f"e2e:{port}"
            row.tests = [f"main:{entry['spec']}", "e2e:" + slug(port)]


# ── Output ─────────────────────────────────────────────────────────────────────────────────────────


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text)).replace("\t", " ").strip()


def write_tsv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = ["\t".join(header)] + ["\t".join(clean(c) for c in r) for r in rows]
    path.write_text("\n".join(body) + "\n")


def md_row(*cells: object) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def md_cell(text: str) -> str:
    return clean(text).replace("|", "\\|")


def render(
    rows: list[Row],
    ops: list[Op],
    log: Path | None,
    earlier: list[Path],
    group_labels: dict[str, str],
    main_e2e: list[Path] | None = None,
) -> str:
    out = ["# Desktop inventory (generated by `scripts/contracts/desktop/inventory.py`; do not edit)", ""]
    backend = [o for o in ops if o.kind != "ipc"]
    groups = sorted({o.group for o in backend})
    with_new = sorted({o.group for o in backend if o.new})
    ipc_groups = sorted({o.group for o in ops if o.kind == "ipc"})
    out += [
        "One row per thing a user of `main`'s desktop app (770108ef16, `apps/desktop`) can do or see, read from",
        "`main`'s own tables. **How each count is made:** windows from every `?win=<kind>` the renderer or main",
        "process names; routes from `APP_ROUTES` (`src/app/routes.ts`) and the chat routes in",
        "`src/app/contrib/surfaces.tsx` (a view in `OVERLAY_VIEWS` counts as kind `overlay`), plus the overlays",
        "`main-window-overlays.tsx` mounts; dialogs, renderer menus (M), chat states (C) and flows (F) from the",
        "hand-written `contracts/desktop/INVENTORY.md`; settings pages from `SECTIONS`, `SettingsView` and the",
        "three subpage tables; settings from the `SECTIONS` keys, the subpage `fields`, every `config.set` key",
        "literal, the leaves of `HermesConfig` (`src/types/hermes.ts`), `SETTINGS_MANIFEST`, every",
        "`hermes-desktop-*`/`hermes.desktop.*` localStorage key and every `.json` file the main process names;",
        "commands from every `id:` row object in `src/app/command-palette/`; shortcuts from `KEYBIND_ACTIONS`",
        "(slot generators expanded) and `globalShortcut.register` sites; slash commands from",
        "`DESKTOP_COMMAND_SPECS` plus the registry rows marked offered (`null`); menu items from",
        "`buildApplicationMenu`, the tray template and the `contextMenu` locale block; IPC from the",
        "`window.hermesDesktop` members in `electron/preload.ts`; extensions from every `*_AREA(S)` constant",
        "and each built-in plugin's `area:` registrations; features from the operation groups below; libraries",
        "from the named imports of each runtime dependency (frameworks and icon sets as one row) plus shiki",
        "themes, KaTeX options, rich fences and `useVirtualizer` sites; scenarios from each `test(...)` title",
        "in `main`'s 146 Playwright specs. **Heuristics** (each one named function in the script):",
        "`area_of_path` (a directory table, then file-name keywords; electron is `main-process`) and",
        "`area_of_words` (keywords of a name or title) place rows; `mechanical_group` (namespace prefix, REST",
        "path segment, IPC namespace), `directory_merges` (namespaces whose call-site files sit >= 75 % in one",
        "feature directory merge) and `apply_groups` (`contracts/desktop/groups.tsv`) group operations;",
        "`apply_wire` takes `new` from `contracts/desktop/wire-map.tsv` then from a same-name method, event or",
        "IPC channel (`tokens` equal); `resolve_needs` gives a row the groups called from its home files;",
        "`built` looks for the row's literal (path, key, id, label) among the quoted literals of this tree's",
        "`apps/desktop` (tests and the judge's fake backend left out), an IPC counterpart, the library in a",
        "`package.json`, a slash command this tree's composer offers, or a counterpart method the renderer",
        "calls; `judge_rows` makes a row `proven` only when every judge capture mapped to it (`captured`, the",
        "`CAPTURE_ROWS` table for dialogs and flows) is structure-equal in the judge log, and, for a flow, an",
        "e2e test here names it; a `setting` row is never `proven` by a screenshot alone (the page shows the",
        "control, not the value reaching config).",
        "",
        f"Judge log: `{log}`." if log else "Judge log: none found (nothing is `proven`).",
        *([f"Earlier runs (evidence of `built` only): {', '.join(f'`{p}`' for p in earlier)}."] if earlier else []),
        *(
            [
                f"Main's own e2e: `{main_e2e[0]}` mapped by `{main_e2e[1]}` to this tree's renderer e2e run"
                f" `{main_e2e[2]}` (`prove_by_main_e2e`: a `scenario` row is `proven` when `main`'s Playwright test"
                " passed on `main` and its mapped port passed here)."
            ]
            if main_e2e
            else []
        ),
        "",
        f"Rows: **{len(rows)}**. Most rows are `absent`: this tree's app does not have them yet.",
        "",
        "## Counts by area x state",
        "",
    ]
    out += count_table(rows, "state", STATES)
    out += ["", "## Counts by area x kind", ""]
    out += count_table(rows, "kind", KINDS)
    out += [
        "",
        "## Operation groups",
        "",
        f"Backend operations used by `main`'s desktop: **{len(backend)}** (rpc {sum(o.kind == 'rpc' for o in backend)},"
        f" server-request {sum(o.kind == 'server-request' for o in backend)},"
        f" event {sum(o.kind == 'event' for o in backend)},"
        f" rest {sum(o.kind == 'rest' for o in backend)}) in **{len(groups)} groups**;"
        f" **{len(with_new)}** groups have a"
        f" counterpart on this tree's wire for at least one operation ({sum(1 for o in backend if o.new)} operations)."
        f" Main-process IPC: {sum(o.kind == 'ipc' for o in ops)} channels in {len(ipc_groups)} namespaces.",
        "",
        "| group | label | ops | with `new` | areas |",
        "|---|---|---|---|---|",
    ]
    for g in groups:
        mine = [o for o in backend if o.group == g]
        areas = sorted({area_of_path(f) for o in mine for f in o.files if not f.startswith("shared/")})
        out.append(
            md_row(
                f"`{g}`", md_cell(group_labels.get(g, "")), len(mine), sum(1 for o in mine if o.new), ", ".join(areas)
            )
        )
    for area in AREAS:
        mine = [r for r in rows if r.area == area]
        out += [
            "",
            f"## {area} ({len(mine)} rows)",
            "",
            "| id | label | kind | state | needs | judge | where |",
            "|---|---|---|---|---|---|---|",
        ]
        for r in mine:
            out.append(
                md_row(
                    f"`{r.id}`",
                    md_cell(r.label)[:100],
                    r.kind,
                    r.state,
                    md_cell(",".join(sorted(r.needs)))[:80],
                    md_cell(r.judge),
                    f"`{r.where}`",
                )
            )
    return "\n".join(out) + "\n"


def count_table(rows: list[Row], attr: str, columns: tuple[str, ...]) -> list[str]:
    counts = collections.Counter((r.area, getattr(r, attr)) for r in rows)
    cols = [c for c in columns if any(counts[(a, c)] for a in AREAS)]
    out = ["| area | " + " | ".join(cols) + " | total |", "|---" * (len(cols) + 2) + "|"]
    for a in AREAS:
        cells = [str(counts[(a, c)]) for c in cols]
        out.append(f"| {a} | " + " | ".join(cells) + f" | {sum(counts[(a, c)] for c in cols)} |")
    out.append(
        "| **total** | " + " | ".join(str(sum(counts[(a, c)] for a in AREAS)) for c in cols) + f" | {len(rows)} |"
    )
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--main", type=Path, required=True)
    ap.add_argument("--tree", type=Path, default=Path(__file__).resolve().parents[3])
    ap.add_argument("--tmp", type=Path, default=Path("/home/dev/workspaces/_refs/tmp"), help="where judge logs live")
    ap.add_argument("--judge-log", type=Path, help="a full judge run of this tree (default: the newest under --tmp)")
    ap.add_argument(
        "--earlier-log", type=Path, action="append", default=[], help="a full judge run at an ancestor (built evidence)"
    )
    ap.add_argument(
        "--main-e2e",
        type=Path,
        help="main's own Playwright results (contracts/desktop/main-e2e.tsv, from scripts/contracts/desktop/main-e2e/)",
    )
    ap.add_argument(
        "--main-e2e-map", type=Path, help="main test -> the rewrite's e2e test (default contracts/desktop/main-e2e-map.tsv)"
    )
    ap.add_argument("--e2e-log", type=Path, help="a finished run of this tree's renderer e2e (with --main-e2e)")
    args = ap.parse_args()
    tree = args.tree
    if args.main_e2e and not args.e2e_log:
        ap.error("--main-e2e needs --e2e-log (the rewrite's side of the comparison)")
    m = Main(args.main)
    locale = Locale(m)
    seam_doc = json.loads((tree / "contracts/desktop/seam.json").read_text())
    index = json.loads((tree / "contracts/desktop/index.json").read_text())
    renderer = seam.read_all(seam.source_files(m.desktop / "src"))
    channels = {c["channel"] for c in seam_doc["new"]["channels"]}
    members = preload_members(m)

    ops = operations(seam_doc, members)
    labels = apply_groups(ops, tree / "contracts/desktop/groups.tsv")
    apply_wire(ops, tree / "contracts/desktop/wire-map.tsv", seam_doc["new"])

    lib_rows, lib_table = libraries(m)
    rows = (
        windows(m)
        + routes(m, locale)
        + main_window_overlays(m, locale)
        + hand_rows(m, tree)
        + settings_pages(m, locale)
        + settings(m, locale, seam_doc["files"])
        + commands(m, locale)
        + shortcuts(m, locale)
        + slash(m, tree_slash(tree))
        + menu_items(m, locale)
        + ipc_rows(m, renderer, channels)
        + extensions(m)
        + feature_rows(ops, labels, m, set())
        + lib_rows
        + scenarios(m)
    )
    uniq: dict[str, Row] = {}
    for r in rows:
        while r.id in uniq:
            r.id += "+"
        uniq[r.id] = r
    rows = sorted(uniq.values(), key=lambda r: (AREAS.index(r.area), KINDS.index(r.kind), r.id))
    resolve_needs(rows, ops)
    log = args.judge_log or newest_judge_log([args.tmp])
    earlier: dict[str, bool] = {}
    for path in args.earlier_log:
        for capture, equal in judge_results(path).items():
            earlier[capture] = earlier.get(capture, False) or equal
    judge_rows(
        rows, index, judge_results(log), earlier, tree_literals(tree), tree_libraries(tree), channels, e2e_names(tree)
    )
    if args.main_e2e:
        mapping = args.main_e2e_map or tree / "contracts/desktop/main-e2e-map.tsv"
        prove_by_main_e2e(rows, args.main_e2e, mapping, args.e2e_log, e2e_names(tree))

    write_tsv(
        tree / "contracts/parity/inventory/desktop.tsv",
        ["surface", "id", "label", "where", "state", "tests", "area", "kind", "needs", "judge"],
        [
            [
                "desktop",
                r.id,
                r.label,
                r.where,
                r.state,
                ",".join(r.tests),
                r.area,
                r.kind,
                ",".join(sorted(r.needs)),
                r.judge,
            ]
            for r in rows
        ],
    )
    areas_of = {o.op: sorted({area_of_path(f) for f in o.files if not f.startswith("shared/")}) for o in ops}
    write_tsv(
        tree / "contracts/desktop/operations.tsv",
        ["op", "kind", "group", "areas", "sites", "new"],
        [[o.op, o.kind, o.group, ",".join(areas_of[o.op]), str(o.sites), o.new] for o in ops],
    )
    write_tsv(tree / "contracts/desktop/libraries.tsv", ["name", "version", "files", "imports", "job"], lib_table)
    main_e2e = [args.main_e2e, mapping, args.e2e_log] if args.main_e2e else None
    doc = render(rows, ops, log, args.earlier_log, labels, main_e2e)
    (tree / "contracts/desktop/INVENTORY-GENERATED.md").write_text(doc + hand_checked(tree))
    print(
        "\n".join(doc.split("## Counts by area x state\n\n", 1)[1].split("\n## Counts by area x kind")[0].split("\n"))
    )
    backend = [o for o in ops if o.kind != "ipc"]
    print(
        f"rows {len(rows)}; operation groups {len({o.group for o in backend})},"
        f" with a counterpart {len({o.group for o in backend if o.new})}"
    )
    return 0


def hand_checked(tree: Path) -> str:
    """Keep the hand-written "Checked by hand" section across regenerations."""
    path = tree / "contracts/desktop/INVENTORY-GENERATED.md"
    if path.exists() and "\n## Checked by hand" in path.read_text():
        return "\n## Checked by hand" + path.read_text().split("\n## Checked by hand", 1)[1]
    return ""


if __name__ == "__main__":
    sys.exit(main())

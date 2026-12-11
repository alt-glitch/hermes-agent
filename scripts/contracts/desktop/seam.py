"""Measure how `main`'s desktop app reaches its backend, and set it beside this tree's wire.

Reads `main`'s checkout (read-only) and this tree, writes `contracts/desktop/seam.json` (every row with
its call sites) and `contracts/desktop/SEAM.md` (the counts). A call site is a string literal in
non-test source naming the method, event, path, channel or file; for REST paths a template literal's
`${...}` holes match a route's `{param}`.

    python3 scripts/contracts/desktop/seam.py --main /home/dev/workspaces/_refs/hermes-baseline
"""

import argparse
import collections
import json
import re
import sys
from pathlib import Path

TEST_FILE = re.compile(r"(\.test\.|\.test-d\.|\.spec\.|\.test-helpers\.|/test/|/tests/|/__tests__/|/e2e/|fixture)")
SOURCE_SUFFIXES = {".ts", ".tsx", ".mts", ".cts", ".mjs", ".cjs", ".js"}
GENERATED = {"gateway-contract.generated.ts"}


def source_files(root: Path) -> list[Path]:
    out = []
    for path in root.rglob("*"):
        rel = path.as_posix()
        if path.suffix not in SOURCE_SUFFIXES or "node_modules" in rel or "/dist" in rel:
            continue
        if TEST_FILE.search(rel) or path.name in GENERATED or not path.is_file():
            continue
        out.append(path)
    return sorted(out)


def read_all(files: list[Path]) -> dict[str, str]:
    return {f.as_posix(): f.read_text(errors="replace") for f in files}


def count_literal(texts: dict[str, str], name: str) -> tuple[int, list[str]]:
    pattern = re.compile(r"['\"`]" + re.escape(name) + r"['\"`]")
    total, where = 0, []
    for file, text in texts.items():
        n = len(pattern.findall(text))
        if n:
            total += n
            where.append(file)
    return total, where


def rpc_table(main: Path) -> dict[str, list[dict]]:
    doc = json.loads((main / "apps/shared/src/gateway-contract.openrpc.json").read_text())
    return {
        "method": doc["methods"],
        "canonical": doc["x-canonical-methods"],
        "server_request": doc["x-server-requests"],
        "event": doc["x-notifications"],
    }


PATH_LITERAL = re.compile(r"['\"`](/api/[A-Za-z0-9_\-./${}()?:=&+ ]*?)(?:[?'\"`]|\$\{\s*(?:query|qs|params|search)\b)")


def normalize_path(raw: str) -> str:
    raw = re.sub(r"\$\{[^}]*\}", "{}", raw)
    raw = raw.split("?")[0].rstrip("/")
    return raw or "/"


def route_regex(template: str) -> re.Pattern[str]:
    parts = re.split(r"(\{[^}]+\})", template)
    body = "".join(r"[^/]+" if p.startswith("{") else re.escape(p) for p in parts)
    return re.compile("^" + body.replace(r"\{\}", r"[^/]+") + "$")


def rest_rows(openapi: dict, texts_by_side: dict[str, dict[str, str]]) -> tuple[list[dict], list[dict]]:
    routes = []
    for template, ops in openapi["paths"].items():
        routes.append({"path": template, "methods": sorted(m.upper() for m in ops), "sites": {}, "files": set()})
    matchers = [(route_regex(r["path"]), r) for r in routes]
    unmatched: dict[str, dict] = {}
    for side, texts in texts_by_side.items():
        for file, text in texts.items():
            for m in PATH_LITERAL.finditer(text):
                used = normalize_path(m.group(1))
                probe = used.replace("{}", "x")
                hits = [r for rx, r in matchers if rx.match(probe)]
                if not hits and used.endswith("{}"):
                    # `${path}${query}`: the trailing hole is the query string.
                    used = used.removesuffix("{}")
                    hits = [r for rx, r in matchers if rx.match(used.replace("{}", "x"))]
                if not hits and m.group(1).endswith("/"):
                    # A literal prefix built on at run time ('/api/plugins/' + name): the routes under it.
                    hits = [r for r in routes if r["path"].startswith(used + "/")][:1]
                if not hits:
                    row = unmatched.setdefault(used, {"path": used, "sites": {}, "files": set()})
                    row["sites"][side] = row["sites"].get(side, 0) + 1
                    row["files"].add(file)
                    continue
                best = min(hits, key=lambda r: r["path"].count("{"))
                best["sites"][side] = best["sites"].get(side, 0) + 1
                best["files"].add(file)
    for row in [*routes, *unmatched.values()]:
        row["files"] = sorted(row["files"])
    return routes, sorted(unmatched.values(), key=lambda r: r["path"])


IPC_CALL = re.compile(r"ipcRenderer\.(invoke|send|sendSync|on|once)\(\s*['\"`]([^'\"`]+)['\"`]")
IPC_MAIN = re.compile(r"ipcMain\.(handle|handleOnce|on|once)\(\s*['\"`]([^'\"`]+)['\"`]")
BRIDGE_MEMBER = re.compile(r"^  ([a-zA-Z][a-zA-Z0-9]*)\s*:", re.M)
BRIDGE_USE = re.compile(r"hermesDesktop\??\.([a-zA-Z][a-zA-Z0-9]*)")
BRIDGE_ALIAS_USE = re.compile(r"\b(?:desktop|bridge\(\))\??\.([a-zA-Z][a-zA-Z0-9]*)")


def ipc_rows(main_desktop: Path, renderer: dict[str, str], electron: dict[str, str]) -> dict:
    preload = (main_desktop / "electron/preload.ts").read_text()
    channels = collections.Counter()
    kinds: dict[str, set[str]] = collections.defaultdict(set)
    for kind, name in IPC_CALL.findall(preload):
        channels[name] += 1
        kinds[name].add(kind)
    handled = set()
    for text in electron.values():
        handled.update(name for _, name in IPC_MAIN.findall(text))
    members = sorted(set(BRIDGE_MEMBER.findall(preload)))
    uses = collections.Counter()
    for text in renderer.values():
        uses.update(BRIDGE_USE.findall(text))
        uses.update(n for n in BRIDGE_ALIAS_USE.findall(text) if n in members)
    return {
        "channels": [
            {"channel": c, "kinds": sorted(kinds[c]), "preload_sites": n, "main_handles_literal": c in handled}
            for c, n in sorted(channels.items())
        ],
        "bridge_members": [{"member": m, "renderer_sites": uses.get(m, 0)} for m in members],
    }


HOME_FILE = re.compile(r"['\"`]([A-Za-z0-9_.\-]+\.(?:json|yaml|yml|db|env|lock|jsonl|pid|sock|log))['\"`]")


def file_rows(electron: dict[str, str]) -> list[dict]:
    counts: collections.Counter[str] = collections.Counter()
    where: dict[str, set[str]] = collections.defaultdict(set)
    for file, text in electron.items():
        for name in HOME_FILE.findall(text):
            if name in {"package.json"}:
                continue
            counts[name] += 1
            where[name].add(file)
    return [{"file": n, "sites": c, "files": sorted(where[n])} for n, c in counts.most_common()]


NEW_METHOD = re.compile(r'Method\(\s*"([a-z_.]+)"')
NEW_CHANNEL = re.compile(r"^\s+'([a-zA-Z][a-zA-Z0-9.]*)':\s*(invoke|send|push)\(", re.M)


def new_tree(tree: Path) -> dict:
    methods = sorted(set(NEW_METHOD.findall((tree / "src/hermes/rpc/methods.py").read_text())))
    channels = []
    for f in sorted((tree / "apps/desktop/ipc").rglob("*.ts")):
        if TEST_FILE.search(f.as_posix()):
            continue
        channels += [{"channel": c, "kind": k} for c, k in NEW_CHANNEL.findall(f.read_text())]
    events = sorted(
        set(re.findall(r'kind:\s*Literal\["([a-z_.]+)"\]', (tree / "src/hermes/rpc/events.py").read_text()))
    )
    return {"methods": methods, "events": events, "channels": channels}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--main", type=Path, required=True)
    ap.add_argument("--openapi", type=Path, required=True, help="main's dashboard app.openapi() as JSON")
    ap.add_argument("--tree", type=Path, default=Path(__file__).resolve().parents[3])
    args = ap.parse_args()
    main_desktop = args.main / "apps/desktop"
    renderer = read_all(source_files(main_desktop / "src"))
    electron = read_all(source_files(main_desktop / "electron"))
    shared = read_all(source_files(args.main / "apps/shared/src"))
    sides = {"renderer": renderer, "electron": electron, "shared": shared}

    rpc = {}
    for kind, rows in rpc_table(args.main).items():
        out = []
        for row in rows:
            name = row["name"]
            entry = {"name": name, "summary": row.get("summary", "")[:160], "sites": {}, "files": []}
            for side, texts in sides.items():
                n, files = count_literal(texts, name)
                if n:
                    entry["sites"][side] = n
                    entry["files"] += files
            out.append(entry)
        rpc[kind] = out

    openapi = json.loads(args.openapi.read_text())
    routes, unmatched = rest_rows(openapi, sides)
    ipc = ipc_rows(main_desktop, renderer, electron)
    files = file_rows(electron)
    new = new_tree(args.tree)

    result = {"rpc": rpc, "rest": routes, "rest_unmatched": unmatched, "ipc": ipc, "files": files, "new": new}
    out_dir = args.tree / "contracts/desktop"
    (out_dir / "seam.json").write_text(json.dumps(result, indent=1) + "\n")
    (out_dir / "SEAM.md").write_text(render(result))
    print((out_dir / "SEAM.md").read_text().split("\n## ")[0])
    return 0


def used(row: dict) -> bool:
    return bool(row["sites"])


def total(row: dict) -> int:
    return sum(row["sites"].values())


def res(sites: dict) -> str:
    """Call sites as renderer/electron/shared."""
    return f"{sites.get('renderer', 0)}/{sites.get('electron', 0)}/{sites.get('shared', 0)}"


def split(sides: collections.Counter) -> str:
    """A call-site total with its renderer / electron / shared split."""
    return f"{sum(sides.values())} ({sides['renderer']} / {sides['electron']} / {sides['shared']})"


def render(r: dict) -> str:
    lines = ["# How `main`'s desktop reaches its backend (generated by `scripts/contracts/desktop/seam.py`)", ""]
    lines.append("| Surface | In `main`'s table | Used by the desktop | Call sites (renderer / electron / shared) |")
    lines.append("|---|---|---|---|")
    for kind, label in [
        ("method", "JSON-RPC methods (`tui_gateway`, OpenRPC)"),
        ("canonical", "canonical JSON-RPC methods (`x-canonical-methods`)"),
        ("server_request", "server-to-client requests"),
        ("event", "events (`x-notifications`)"),
    ]:
        rows = r["rpc"][kind]
        u = [x for x in rows if used(x)]
        sides = collections.Counter()
        for x in u:
            sides.update(x["sites"])
        lines.append(f"| {label} | {len(rows)} | {len(u)} | {split(sides)} |")
    u = [x for x in r["rest"] if used(x)]
    sides = collections.Counter()
    for x in u:
        sides.update(x["sites"])
    ops = sum(len(x["methods"]) for x in u)
    lines.append(
        f"| REST routes (dashboard server, `/api/*`) | {len(r['rest'])} | {len(u)} ({ops} operations)"
        f" | {split(sides)} |"
    )
    um = r["rest_unmatched"]
    lines.append(f"| REST paths named but not in the server's table | - | {len(um)} | {sum(total(x) for x in um)} |")
    ch = r["ipc"]["channels"]
    lines.append(
        f"| IPC channels (preload) | {len(ch)} | {len(ch)} | {sum(x['preload_sites'] for x in ch)} preload sites |"
    )
    bm = r["ipc"]["bridge_members"]
    lines.append(
        f"| `window.hermesDesktop` members | {len(bm)} | {sum(1 for x in bm if x['renderer_sites'])}"
        f" | {sum(x['renderer_sites'] for x in bm)} renderer sites |"
    )
    lines.append(f"| files the main process names | - | {len(r['files'])} | {sum(x['sites'] for x in r['files'])} |")
    new = r["new"]
    lines.append(
        "| this tree: wire methods / events / IPC channels"
        f" | {len(new['methods'])} / {len(new['events'])} / {len(new['channels'])} | | |"
    )
    lines.append("")
    for kind in ("method", "canonical", "server_request", "event"):
        lines.append(f"## JSON-RPC {kind}: used by the desktop, by call sites")
        lines.append("")
        lines.append("| name | sites (r/e/s) | same name in this tree's wire |")
        lines.append("|---|---|---|")
        names = set(new["methods"]) | set(new["events"])
        for x in sorted((x for x in r["rpc"][kind] if used(x)), key=lambda x: -total(x)):
            s = x["sites"]
            lines.append(f"| `{x['name']}` | {total(x)} ({res(s)}) | {'yes' if x['name'] in names else ''} |")
        unused = [x["name"] for x in r["rpc"][kind] if not used(x)]
        lines.append("")
        lines.append(f"Not named by the desktop ({len(unused)}): " + ", ".join(f"`{n}`" for n in unused))
        lines.append("")
    lines.append("## REST routes used by the desktop, by call sites")
    lines.append("")
    lines.append("| route | operations | sites (r/e/s) |")
    lines.append("|---|---|---|")
    for x in sorted((x for x in r["rest"] if used(x)), key=lambda x: (-total(x), x["path"])):
        s = x["sites"]
        lines.append(f"| `{x['path']}` | {' '.join(x['methods'])} | {total(x)} ({res(s)}) |")
    lines.append("")
    lines.append(
        "REST paths the desktop names that the dashboard server does not route (plugin, webapp or relay prefixes):"
    )
    lines.append("")
    for x in um:
        lines.append(f"- `{x['path']}` ({total(x)}: {', '.join(Path(f).name for f in x['files'][:3])})")
    lines.append("")
    lines.append("## `window.hermesDesktop` members by renderer call sites")
    lines.append("")
    lines.append(
        ", ".join(f"`{x['member']}` {x['renderer_sites']}" for x in sorted(bm, key=lambda x: -x["renderer_sites"]))
    )
    lines.append("")
    lines.append("## Files the main process names (HERMES_HOME and its own user-data directory)")
    lines.append("")
    lines.append(", ".join(f"`{x['file']}` {x['sites']}" for x in r["files"]))
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())

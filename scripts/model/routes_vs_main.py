"""The route each real home names, as `main` resolves it and as the rewrite does, for every profile and
every `config.yaml*` generation in it.

    python3 scripts/model/routes_vs_main.py --fixtures DIR --scratch DIR \
        --main-python PATH --rewrite WORKTREE [--home NAME ...] [--jobs N]

The fixtures are never touched: per home and side, the files a route depends on (`auth.json`, `.env`,
`config.yaml`, `shared/`, `.copilot_jwt.json`, `.anthropic_oauth.json`, `plugins/`, for the root and each
named profile) are copied under --scratch, and before each case they are put back as the fixture has
them, with the generation under test as the profile's `config.yaml`. Both sides run offline (`unshare
-rn`), with `HOME` an empty scratch directory, through `_route_probe_main.py` (`main`'s
`resolve_runtime_provider`, its model normalisation) and `_route_probe_rewrite.py` (`inventory`, which
resolves as a turn does).

A route is (provider, base URL, wire, model id, credential by name). The report (under --scratch) lists
each case; stdout prints counts and every distinct mismatch, named by field and shape, never by value.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
COPIED = ("auth.json", ".env", "config.yaml", "shared", ".copilot_jwt.json", ".anthropic_oauth.json")
B_SH = "/home/dev/workspaces/_refs/b.sh"
# Providers this build serves, or `main` serves from its core; any other id `main` resolves is a plugin's.
BUILT_IN = frozenset(
    __import__("tomllib")
    .loads((HERE.parents[1] / "src/hermes/model/providers.toml").read_text(encoding="utf-8"))
    .keys()
) | {"copilot", "custom", "openrouter"}


@dataclass(frozen=True)
class Case:
    home: str
    profile: str  # "" = the root
    generation: str  # the config file name used as config.yaml
    provider: str = ""  # a what-if: `model.provider` set to a named entry the file declares
    model: str = ""


def profiles(root: Path) -> list[str]:
    folder = root / "profiles"
    found = [""]
    if folder.is_dir():
        found += sorted(p.name for p in folder.iterdir() if p.is_dir() and not p.name.startswith("."))
    return found


def generations(folder: Path) -> list[str]:
    return sorted(
        p.name
        for p in folder.iterdir()
        if p.is_file()
        and p.name.startswith("config.yaml")
        and not p.name.startswith("._")
        and not p.name.endswith((".lock", ".tmp"))
    )


def place(source: Path, target: Path, *, plugins: bool) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name in (*COPIED, *(("plugins",) if plugins else ())):
        src, dst = source / name, target / name
        if dst.is_dir() and not dst.is_symlink():
            if name == "plugins":
                continue  # copied once; nothing in a route resolution writes it
            shutil.rmtree(dst)
        elif dst.exists() or dst.is_symlink():
            dst.unlink()
        if src.is_dir():
            shutil.copytree(src, dst, symlinks=True)
        elif src.is_file():
            shutil.copy2(src, dst)


def distinct(tree: Path) -> None:
    """Give every redacted secret its own value. The fixtures replace each secret with a placeholder per
    kind (`REDACTED_API_KEY`, ...), so two different keys read as one; the judge names a credential by
    where its value is found, which needs one value per place. Deterministic, the same on both sides."""
    import hashlib
    import re

    def tag(where: str, text: str) -> str:
        return text + "_" + hashlib.sha256(where.encode()).hexdigest()[:8] if text.startswith("REDACTED_") else text

    for path in sorted(tree.rglob("*")):
        if "plugins" in path.relative_to(tree).parts or not path.is_file():
            continue
        name = path.relative_to(tree).as_posix()
        if path.name == ".env":
            lines = path.read_text(encoding="utf-8", errors="surrogateescape").splitlines(keepends=True)
            out = []
            for line in lines:
                match = re.match(
                    r"(\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*['\"]?)(REDACTED_[A-Za-z0-9_]*)(.*)", line, re.S
                )
                out.append(
                    match.group(1) + tag(f"{name}:{match.group(2)}", match.group(3)) + match.group(4) if match else line
                )
            path.write_text("".join(out), encoding="utf-8", errors="surrogateescape")
        elif path.suffix == ".json":
            try:
                document = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                continue

            def walk(value, where):
                if isinstance(value, dict):
                    return {k: walk(v, f"{where}.{k}") for k, v in value.items()}
                if isinstance(value, list):
                    return [walk(v, f"{where}[{i}]") for i, v in enumerate(value)]
                return tag(where, value) if isinstance(value, str) else value

            path.write_text(json.dumps(walk(document, name), indent=2, ensure_ascii=False), encoding="utf-8")


def prepare(fixture: Path, tree: Path, case: Case) -> Path:
    tree.mkdir(parents=True, exist_ok=True)
    place(fixture, tree, plugins=True)
    for name in profiles(fixture)[1:]:
        place(fixture / "profiles" / name, tree / "profiles" / name, plugins=True)
    home = tree / "profiles" / case.profile if case.profile else tree
    source = (fixture / "profiles" / case.profile) if case.profile else fixture
    if (home / "config.yaml").exists():
        (home / "config.yaml").unlink()
    if (source / case.generation).is_file():
        shutil.copy2(source / case.generation, home / "config.yaml")
    if case.provider:
        import yaml

        document = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8"))
        section = document.get("model") if isinstance(document.get("model"), dict) else {}
        section = {k: v for k, v in section.items() if k not in ("base_url", "api_key", "api_mode")}
        section.update(provider=case.provider, **({"default": case.model} if case.model else {}))
        document["model"] = section
        (home / "config.yaml").write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    distinct(tree)
    return home


def run_probe(side: str, home: Path, account: Path, args: argparse.Namespace) -> dict[str, dict]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(account),
        "LANG": "C.UTF-8",
        "XDG_CONFIG_HOME": str(account / ".config"),
        "XDG_CACHE_HOME": str(account / ".cache"),
    }
    if side == "main":
        command = [B_SH, args.main_python, str(HERE / "_route_probe_main.py")]
        env["BENCH_HOME"] = str(home)
    else:
        command = [
            f"{args.rewrite}.sh" if not args.rewrite.endswith(".sh") else args.rewrite,
            str(Path(args.rewrite_tree) / ".venv/bin/python"),
            str(HERE / "_route_probe_rewrite.py"),
        ]
        env["BENCH_HOME"] = str(home)
    try:
        done = subprocess.run(["unshare", "-rn", *command], env=env, capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        return {"model": {"error": "Timeout", "message": ""}}
    found = {}
    for line in done.stdout.splitlines():
        if line.startswith("ROUTE "):
            record = json.loads(line[6:])
            found[record.pop("role")] = record
    return found or {"model": {"error": "NoOutput", "message": (done.stderr.strip().splitlines() or [""])[-1][:160]}}


def compare(main: dict, mine: dict) -> list[str]:
    if not main.get("error") and not main.get("model") and not main.get("credential") and mine.get("error"):
        return []  # `main` falls to OpenRouter with no key and no model: its first request fails, as ours does
    if main.get("error") or mine.get("error"):
        if main.get("error") and mine.get("error"):
            return []
        if mine.get("error") and not main.get("error") and main.get("provider") not in BUILT_IN:
            return [f"plugin provider {main.get('provider')} (plugins lead)"]
        return [f"refusal: main={main.get('error') or 'route'} rewrite={mine.get('error') or 'route'}"]
    found = []
    # A provider that is code (`main`'s `auth_type: external_process`, a plugin transport row here) has no
    # endpoint and no HTTP key: `main` fills the route with `process://<id>` and a placeholder key, this build
    # with a `.plugin.invalid` URL and none; the transport gets its pool row itself. Compared: provider, wire, model.
    process = str(main.get("base_url") or "").startswith("process://") and str(mine.get("base_url") or "").endswith(
        ".plugin.invalid")
    for key in ("provider", "api_mode", "model") if process else ("provider", "base_url", "api_mode", "model"):
        if (main.get(key) or "") != (mine.get(key) or ""):
            found.append(key)
    if process:
        return found
    a, b = same_token(main.get("credential")), same_token(mine.get("credential"))
    if a != b and not (a & b):
        found.append("credential")
    return found


def same_token(names: list[str] | None) -> set[str]:
    """A Nous login's `agent_key` is its access token (`main`'s `with_agent_key` since the minted key was
    retired; `agent_key_id` is null on every real login), but the redaction labels the two differently
    (`REDACTED_JWT`, `REDACTED_ACCESS_TOKEN`): the judge reads them as one name."""
    return {n.replace(".agent_key", ".access_token") for n in names or []}


def shape(main: dict, mine: dict, fields: list[str]) -> str:
    """A mismatch described by kind, with provider ids (public) and credential names (names, not values)."""
    parts = []
    for name in fields:
        if name.startswith("plugin provider"):
            parts.append(name)
        elif name.startswith("refusal"):
            parts.append(f"{name} ({main.get('message') or mine.get('message')})")
        elif name == "credential":
            parts.append(
                f"credential main={sorted(main.get('credential') or [])} rewrite={sorted(mine.get('credential') or [])}"
            )
        elif name in ("provider", "api_mode"):
            parts.append(f"{name} main={main.get(name)} rewrite={mine.get(name)}")
        else:
            parts.append(f"{name} differs (provider main={main.get('provider')})")
    return "; ".join(parts)


def what_ifs(folder: Path) -> list[tuple[str, str]]:
    """(provider, model) for every named entry the live config declares, under each name a user may
    give it (`custom:<key>`, as `main`'s picker writes it, and the bare key)."""
    import yaml

    try:
        document = yaml.safe_load((folder / "config.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return []
    found = []
    entries = [(k, v) for k, v in (document.get("providers") or {}).items() if isinstance(v, dict)]
    entries += [(str(e.get("name") or ""), e) for e in document.get("custom_providers") or [] if isinstance(e, dict)]
    for key, entry in entries:
        if not key or not (entry.get("base_url") or entry.get("api") or entry.get("url")):
            continue  # an overlay of a built-in provider (its model list), not an endpoint of its own
        models = entry.get("models")
        model = str(
            entry.get("default_model") or entry.get("model") or next(iter(models), "")
            if models
            else entry.get("default_model") or entry.get("model") or ""
        )
        slug = key.lower().replace(" ", "-")
        found += [(f"custom:{slug}", model), (key, model)]
    return found


def run_home(fixture: Path, scratch: Path, args: argparse.Namespace) -> list[dict]:
    results = []
    account = scratch / "account"
    account.mkdir(parents=True, exist_ok=True)
    for profile in profiles(fixture):
        folder = fixture / "profiles" / profile if profile else fixture
        cases = [Case(fixture.name, profile, g) for g in generations(folder) or ["config.yaml"]]
        cases += [Case(fixture.name, profile, "config.yaml", p, m) for p, m in what_ifs(folder)]
        for case in cases:
            generation = case.generation + (f"+provider={case.provider}" if case.provider else "")
            routes = {}
            for side in ("main", "rewrite"):
                home = prepare(fixture, scratch / side, case)
                routes[side] = run_probe(side, home, account, args)
            for role in sorted(set(routes["main"]) | set(routes["rewrite"]), key=lambda r: (r != "model", r)):
                main, mine = (
                    routes["main"].get(role, {"error": "Absent"}),
                    routes["rewrite"].get(role, {"error": "Absent"}),
                )
                fields = compare(main, mine)
                results.append(
                    {
                        "case": {**case.__dict__, "role": role},
                        "main": main,
                        "rewrite": mine,
                        "mismatch": fields,
                        "shape": f"{role.split('[')[0]}: " + shape(main, mine, fields) if fields else "",
                    }
                )
                print(
                    f"  {fixture.name}/{profile or '(root)'}/{generation} {role}: "
                    f"{'same' if not fields else ', '.join(fields)}",
                    file=sys.stderr,
                    flush=True,
                )
    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--main-python", required=True)
    parser.add_argument("--rewrite", required=True, help="the worktree's wrapper (…/wt2/<id>.sh)")
    parser.add_argument("--rewrite-tree", required=True)
    parser.add_argument("--home", action="append")
    parser.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args()
    homes = [p for p in sorted(args.fixtures.iterdir()) if p.is_dir() and (not args.home or p.name in args.home)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        batches = list(pool.map(lambda home: run_home(home, args.scratch / home.name, args), homes))
    results = [r for batch in batches for r in batch]
    (args.scratch / "routes.json").write_text(json.dumps(results, indent=2))
    same = sum(1 for r in results if not r["mismatch"])
    both_refuse = sum(1 for r in results if not r["mismatch"] and r["main"].get("error"))
    roles = collections.Counter(r["case"]["role"].split("[")[0] for r in results)
    print(
        f"routes {len(results)} ({', '.join(f'{k} {v}' for k, v in sorted(roles.items()))}): same {same} "
        f"(both refuse {both_refuse}), differ {len(results) - same}"
    )
    by_field = collections.Counter(f.split(":")[0] for r in results for f in r["mismatch"])
    print("by field: " + ", ".join(f"{k} {v}" for k, v in sorted(by_field.items())))
    distinct = collections.Counter(r["shape"] for r in results if r["mismatch"])
    for text, count in distinct.most_common():
        print(f"  {count:3d} x {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

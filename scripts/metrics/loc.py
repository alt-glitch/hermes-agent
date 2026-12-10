#!/usr/bin/env python3
"""Count tracked lines by kind and by area, for the before/after table in DECISIONS.md.

Usage: scripts/metrics/loc.py [REV]      (REV defaults to the working tree's tracked files)

Kinds: source (shipped code), test, docs (prose), data (config, locale tables,
lockfiles, schemas), binary (skipped). One line per (kind, area) pair, plus totals.
"""

import subprocess
import sys
from collections import Counter
from pathlib import PurePosixPath

CODE = {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".rs", ".sh", ".ps1",
        ".fish", ".nix", ".css", ".html", ".tla", ".swift", ".go"}
DOCS = {".md", ".mdx", ".txt", ".rst", ".tex", ".bst", ".sty"}
DATA = {".json", ".yaml", ".yml", ".toml", ".lock", ".cfg", ".example", ".svg", ".xml", ".plist"}
TEST_DIRS = {"tests", "tests-js", "e2e", "__tests__", "evals"}


def kind(path: PurePosixPath) -> str | None:
    name, parts = path.name, set(path.parts[:-1])
    suffix = path.suffix.lower()
    verification = path.parts[0] in {"formal", "contracts"}  # models and golden files, new in the rewrite
    if verification or parts & TEST_DIRS or ".test." in name or ".spec." in name or name.startswith("test_"):
        return "test" if verification or suffix in CODE | DATA | DOCS or not suffix else None
    if ".generated." in name or name in {"uv.lock", "pnpm-lock.yaml", "package-lock.json", "flake.lock", "Cargo.lock"}:
        return "data"
    if suffix in CODE or (not suffix and name in {"hermes", "activate", "justfile", "Dockerfile"}):
        return "source"
    if suffix in DOCS:
        return "docs"
    if suffix in DATA:
        return "data"
    return None


def main() -> None:
    rev = sys.argv[1] if len(sys.argv) > 1 else None
    if rev:
        listing = subprocess.run(["git", "ls-tree", "-r", "--name-only", "-z", rev],
                                 check=True, capture_output=True).stdout
    else:
        listing = subprocess.run(["git", "ls-files", "-z"], check=True, capture_output=True).stdout
    by_kind: Counter[str] = Counter()
    by_area: Counter[tuple[str, str]] = Counter()
    files: Counter[str] = Counter()
    for raw in listing.split(b"\0"):
        if not raw:
            continue
        path = PurePosixPath(raw.decode("utf-8", "surrogateescape"))
        k = kind(path)
        if k is None:
            continue
        if rev:
            blob = subprocess.run(["git", "cat-file", "blob", f"{rev}:{path}"],
                                  check=True, capture_output=True).stdout
        else:
            try:
                with open(path, "rb") as fh:
                    blob = fh.read()
            except (FileNotFoundError, IsADirectoryError):
                continue
        lines = blob.count(b"\n")
        area = path.parts[0] if len(path.parts) > 1 else "(root)"
        if area == "apps" and len(path.parts) > 2:
            area = f"apps/{path.parts[1]}"
        by_kind[k] += lines
        by_area[(k, area)] += lines
        files[k] += 1
    for k in ("source", "test", "docs", "data"):
        print(f"{k:7} {by_kind[k]:>9} lines {files[k]:>6} files")
    print(f"{'total':7} {sum(by_kind.values()):>9} lines {sum(files.values()):>6} files")
    for (k, area), n in sorted(by_area.items(), key=lambda kv: (kv[0][0], -kv[1])):
        if n >= 500:
            print(f"  {k:7} {n:>9} {area}")


if __name__ == "__main__":
    main()

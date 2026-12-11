"""Text patterns in the agent package: where `re` may be used, and how much.

The conversation is typed parts (`hermes.agent.conversation`): no reader recovers what a row is
from its text. A regular expression is therefore only allowed on a boundary where outside text
arrives as text (a stored row from before parts were kept, a model's reply, a user's file, a
command's output) or where Hermes validates an id it writes. `patterns.toml` beside this file
declares each module that may import `re`, the boundary it sits on, why, and how many pattern
uses it has (`re.compile`, `re.sub`, `re.match`, ...). The check fails on a module that imports
`re` without a declaration, on a count above its declaration (a new pattern), and on a count
below it (lower the declaration: the file only shrinks), so a pattern moved onto parts stays gone.

    python3 scripts/lint/patterns.py            # check; exit 1 on an undeclared module or a changed count
    python3 scripts/lint/patterns.py --list     # each module's count
"""

import argparse
import ast
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DECLARED = Path(__file__).resolve().parent / "patterns.toml"
PACKAGES = ("src/hermes/agent",)
USES = frozenset({"compile", "sub", "subn", "match", "search", "findall", "finditer", "fullmatch", "split"})


def measure(path: Path) -> int | None:
    """How many pattern uses *path* has; None when it does not import `re`."""
    tree = ast.parse(path.read_text(encoding="utf-8"), str(path))
    imports = any((isinstance(n, ast.Import) and any(a.name == "re" for a in n.names))
                  or (isinstance(n, ast.ImportFrom) and n.module == "re") for n in ast.walk(tree))
    if not imports:
        return None
    return sum(1 for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
               and isinstance(n.func.value, ast.Name) and n.func.value.id == "re" and n.func.attr in USES)


def found() -> dict[str, int]:
    out: dict[str, int] = {}
    for package in PACKAGES:
        for path in sorted((ROOT / package).rglob("*.py")):
            if (count := measure(path)) is not None:
                out[path.relative_to(ROOT).as_posix()] = count
    return out


def problems(declared: dict[str, dict[str, object]], actual: dict[str, int]) -> list[str]:
    out = []
    for module, count in actual.items():
        entry = declared.get(module)
        if entry is None:
            out.append(f"{module}: imports re ({count} uses) on no declared boundary")
        elif count > int(str(entry["count"])):
            out.append(f"{module}: {count} pattern uses, declared {entry['count']} (a new pattern)")
        elif count < int(str(entry["count"])):
            out.append(f"{module}: {count} pattern uses, declared {entry['count']}: lower the declaration")
    out += [f"{module}: declared but imports no re: remove the entry" for module in declared if module not in actual]
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()
    actual = found()
    if args.list:
        for module, count in actual.items():
            print(f"{count:3d}  {module}")
        return 0
    declared = tomllib.loads(DECLARED.read_text(encoding="utf-8")).get("module", {})
    found_problems = problems(declared, actual)
    for line in found_problems:
        print(line)
    return 1 if found_problems else 0


if __name__ == "__main__":
    sys.exit(main())

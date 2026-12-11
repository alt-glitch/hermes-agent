"""The shape of the Python tree, in numbers: the judge of the structure round.

    .venv/bin/python scripts/structure/measure.py [--root CHECKOUT]

Prints, for `src/` (`hermes`, `pm`) and the plugin SDK:
- modules named `_something.py` (dunder files not counted), in total and per top-level package;
- underscore directories;
- the largest directories by module count;
- imports that cross from one top-level package into an underscore-named module of another;
- boundary violations by `scripts/lint/boundaries.py`'s rules, and the size of its baseline.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "lint"))

import boundaries  # noqa: E402  # ty: ignore[import-not-found]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=boundaries.ROOT)
    root = parser.parse_args(argv).root.resolve()
    modules = boundaries.discover(root)
    config = boundaries.load_config()
    files = [m for m in modules.values() if m.path.name not in ("__init__.py", "__main__.py")]
    under = [m for m in files if m.path.name.startswith("_")]
    by_package: Counter[str] = Counter()
    total: Counter[str] = Counter()
    for m in files:
        owner = boundaries.component(m.name, config.components) or "?"
        total[owner] += 1
        by_package[owner] += m.path.name.startswith("_")
    print(f"underscore modules: {len(under)} of {len(files)}")
    for name, count in sorted(total.items(), key=lambda kv: -by_package[kv[0]] / kv[1]):
        print(f"  {name:18} {by_package[name]:4} of {count:4}  {100 * by_package[name] // count:3}%")
    dirs = sorted(
        {
            p.parent
            for m in modules.values()
            for p in [m.path]
            if any(part.startswith("_") and not part.startswith("__") for part in p.parent.relative_to(root).parts[2:])
        }
    )
    print(f"underscore directories: {len(dirs)}" + "".join(f"\n  {d.relative_to(root)}" for d in dirs))
    sizes = Counter(m.path.parent for m in files)
    print("largest directories (modules, not counting __init__ and __main__):")
    for directory, count in sizes.most_common(8):
        print(f"  {count:4}  {directory.relative_to(root)}")
    reach = set()
    for m in modules.values():
        source = boundaries.component(m.name, config.components)
        for edge in boundaries.edges(m, modules):
            owner = boundaries.component(edge.target, config.components)
            if owner in (None, source) or edge.by_name:
                continue
            steps = [*edge.target.split(".")[len(owner.split(".")) :], *([edge.attr] if edge.attr else [])]
            if any(s.startswith("_") and not s.startswith("__") for s in steps):
                reach.add((m.name, edge.line))
    print(f"import statements reaching into another package's underscore module: {len(reach)}")
    found = boundaries.violations(root, config)
    kinds = Counter(v.kind for v in found)
    baseline = boundaries.read_baseline(root / "scripts/lint/boundaries-baseline.txt")
    print(
        f"boundary violations (module pairs): {len(found)} ({kinds['private']} past __all__, "
        f"{kinds['layer']} upward); baseline lines: {len(baseline)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

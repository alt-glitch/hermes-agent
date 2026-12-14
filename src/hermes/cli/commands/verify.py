"""`hermes verify`: detect the project's run recipe (or read the saved one) and smoke-test it (`main`'s
`hermes_cli/verify_cmd.py`). The recipe and the pass are `hermes.services.verify`'s; this prints them.

`main` also records each pass in its verification evidence ledger, which its turn-end guard reads; this
build has neither, so nothing is recorded (the output and exit code are `main`'s).
"""

import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent.prompt.coding import verify_commands
from hermes.core.units import seconds
from hermes.services.verify import recipes, runner

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.verify import Verify


def _status(r: runner.Readiness) -> str:
    return f"ready (HTTP {r.status_code})" if r.ready else f"not ready ({r.error or 'timeout'})"


def _report(recipe: recipes.Recipe, source: str, result: runner.VerifyResult) -> None:
    print(f"Recipe: {recipe.name} ({recipe.kind}) — source: {source}")
    print()
    if result.phases:
        width = max(len(p.phase) for p in result.phases)
        for p in result.phases:
            status = "PASS" if p.ok else ("TIMEOUT" if p.timed_out else "FAIL")
            print(f"  {p.phase.ljust(width)}  {status:<7}  {p.duration:6.1f}s  {p.command}")
    else:
        print("  (no phases executed)")
    if (r := result.readiness) is not None:
        width = max(5, max((len(p.phase) for p in result.phases), default=5))
        print(f"  {'start'.ljust(width)}  {'PASS' if r.ready else 'FAIL':<7}  {r.duration:6.1f}s  {recipe.start}")
        print()
        print(f"Readiness: {r.url} -> {_status(r)}")
    print()
    print(f"Result: {'OK' if result.ok else 'FAILED'}")
    for p in result.phases:
        if not p.ok:
            print(f"\n--- output tail: {p.phase} ({p.command}) ---")
            print(p.output_tail.rstrip())
    if result.readiness is not None and not result.readiness.ready and result.readiness.output_tail:
        print("\n--- output tail: start ---")
        print(result.readiness.output_tail.rstrip())


def main(ctx: Context[Verify]) -> int:
    args = ctx.args
    root = Path(args.path or ".").resolve()
    if not root.is_dir():
        print(f"error: not a directory: {root}", file=sys.stderr)
        return 2
    recipe, source = recipes.load_or_detect(root)
    if recipe is None:
        if args.json:
            print(json.dumps({"ok": False, "error": "no-recipe", "root": str(root)}))
        else:
            print(f"No recognizable project found at {root}.\n"
                  f"Create {recipes.manifest_path(root)} to define a recipe manually.", file=sys.stderr)
        return 1
    if source == "detected":   # a saved manifest is the person's word: nothing is added to it
        recipe = recipe.with_tests(verify_commands(root))
    if args.port:
        recipe = replace(recipe, port=args.port)
    if args.save:
        saved = recipes.save_manifest(root, recipe)
        if not args.json:
            print(f"Saved manifest: {saved}")
    if args.detect_only:
        print(json.dumps({"source": source, "recipe": recipe.json()}, indent=None if args.json else 2))
        return 0
    result = runner.run(root, recipe, ctx.environ, phases=tuple(args.phase or ()),
                        phase_timeout=seconds(args.timeout), ready_timeout=seconds(args.ready_timeout),
                        skip_start=args.skip_start, port=args.port)
    if args.json:
        print(json.dumps({**result.json(), "source": source}))
        return 0 if result.ok else 1
    _report(recipe, source, result)
    return 0 if result.ok else 1

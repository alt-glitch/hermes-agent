"""The spec table names each built-in tool's handler, availability check, renderer and guard as
"module:function", loaded on first use by the registry's one seam (`registry.types.resolve_ref`). A path
that names nothing would fail only when a user calls that tool; this resolves every one of them now, and
checks that each names a function of this tree (the cron tool lives in `hermes.cron`)."""

import inspect

import pytest

from hermes.tools import registry
from hermes.tools.registry.types import resolve_ref

SPECS = registry.load()
REFS = sorted({(name, field, ref) for name, spec in SPECS.items()
               for field in ("handler", "available", "render", "guard")
               if isinstance(ref := getattr(spec, field), str)})


def test_the_table_names_its_functions_by_path() -> None:
    assert len(REFS) > 40


@pytest.mark.parametrize(("tool", "field", "ref"), REFS, ids=[f"{t}.{f}" for t, f, _ in REFS])
def test_every_named_function_resolves(tool: str, field: str, ref: str) -> None:
    module, sep, name = ref.partition(":")
    assert sep and module.startswith("hermes.") and name, ref
    target = resolve_ref(ref)
    assert callable(target) and not inspect.isclass(target), (tool, field, ref)

"""Run with `main`'s Python (cwd = main's checkout): print the ACP methods `main`'s agent serves as JSON rows.

The table is the SDK's own router (`acp.agent.router.build_agent_router`, with the unstable protocol on as
`acp_adapter/entry.py` runs it) built over `HermesACPAgent`; a method is served when the router found a handler for
it that `HermesACPAgent` (or a mixin of it) defines, not a stub of the SDK's `acp.Agent` protocol.
"""

import inspect
import json
import sys
from pathlib import Path


def _handler(route: object, agent: object) -> object | None:
    """The bound agent method a route's wrapper closes over."""
    stack = [getattr(route, "func", None)]
    while stack:
        func = stack.pop()
        for cell in getattr(func, "__closure__", None) or ():
            value = cell.cell_contents
            if inspect.ismethod(value) and value.__self__ is agent:
                return value
            if inspect.isfunction(value):
                stack.append(value)
    return None


def main() -> None:
    root = Path.cwd().resolve()
    import acp
    from acp.agent.router import build_agent_router
    from acp_adapter.server import HermesACPAgent

    agent = HermesACPAgent.__new__(HermesACPAgent)
    router = build_agent_router(agent, use_unstable_protocol=True)
    sdk = {k for k in acp.Agent.__mro__ if k is not object}
    out = []
    for kind, routes in (("request", router._requests), ("notification", router._notifications)):
        for method, route in routes.items():
            bound = _handler(route, agent)
            if bound is None:
                continue
            owner = next(k for k in type(agent).__mro__ if bound.__name__ in vars(k))
            if owner in sdk:
                continue
            code = inspect.unwrap(bound.__func__).__code__
            where = f"{Path(code.co_filename).resolve().relative_to(root).as_posix()}:{code.co_firstlineno}"
            doc = (inspect.getdoc(bound) or "").split("\n")[0]
            out.append({"id": method, "label": f"{kind}: {doc}" if doc else kind, "where": where})
    json.dump(sorted(out, key=lambda r: r["id"]), sys.stdout)


if __name__ == "__main__":
    main()

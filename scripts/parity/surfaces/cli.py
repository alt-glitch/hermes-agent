"""`hermes` command paths (`cli`) and their arguments (`cli-flags`).

`main`: its argparse tree, built by importing `hermes_cli.main._build_cli_parser` in `main`'s Python
(`probes/main_cli.py`). The rewrite: its static command table (`hermes.cli.table`), where a path whose
`handler` is None is not built (it answers "not in this build"). A flag exists when its path is built and
the table lists it; whether the handler honours it is what a comparison test proves.
"""

import functools
import importlib
from pathlib import Path

from rows import Row, Surface, run_in_main


_PROBES = Path(__file__).resolve().parents[1] / "probes"

# Top-level command -> the lead whose plan owns it (services.md "The map", cli.md, the overall lead's queue).
# A command not listed is the cli lead's.
OWNERS = {
    **dict.fromkeys(
        ("setup", "model", "update", "backup", "import", "kanban", "project", "memory", "insights", "webhook",
         "pause", "resume", "debug", "security", "worktree", "migrate", "secrets", "vault", "egress", "console",
         "cloud", "journey", "pets", "verify", "monitoring", "prompt-size", "moa", "fallback", "portal", "proxy",
         "usage", "codex-runtime"),
        "services"),
    **dict.fromkeys(("uninstall",), "pm"),
    **dict.fromkeys(("login", "logout", "auth"), "model"),
    **dict.fromkeys(("cron",), "cron"),
    **dict.fromkeys(("gateway", "whatsapp", "whatsapp-cloud", "slack", "send", "peer"), "gateway"),
    **dict.fromkeys(("lsp", "mcp", "computer-use", "browser", "hooks", "approvals", "bundles", "curator", "skills",
                     "connectors"), "tools"),
    **dict.fromkeys(("checkpoints",), "agent"),
    **dict.fromkeys(("plugins",), "plugins"),
    **dict.fromkeys(("acp", "serve"), "rpc"),
    **dict.fromkeys(("desktop",), "desktop-main"),
}


@functools.cache
def _main_probe(main: Path, scratch: Path) -> dict[str, list[dict[str, str]]]:
    data = run_in_main(main, _PROBES / "main_cli.py", scratch)
    assert isinstance(data, dict)
    return data


def _scratch() -> Path:
    return Path("/home/dev/workspaces/_refs/tmp/parity/main-probe")


def main_rows(main: Path) -> list[Row]:
    return [Row("cli", r["id"], r["label"], r["where"]) for r in _main_probe(main, _scratch())["cli"]]


def main_flag_rows(main: Path) -> list[Row]:
    return [Row("cli-flags", r["id"], r["label"], r["where"]) for r in _main_probe(main, _scratch())["cli-flags"]]


def _arg_id(flags: tuple[str, ...], options: dict[str, object]) -> str:
    if flags and flags[0].startswith("-"):
        longs = [f for f in flags if f.startswith("--")]
        return (longs or list(flags))[0]
    return f"<{options.get('dest') or flags[0]}>"


@functools.cache
def _table() -> tuple[tuple[Row, ...], tuple[Row, ...]]:
    from hermes.cli.spec import Arg  # noqa: PLC0415 - the rewrite is imported only when the ledger runs
    from hermes.cli.table import COMMANDS, ROOT  # noqa: PLC0415

    specs = [ROOT]
    for module in dict.fromkeys(top.module for top in COMMANDS):
        specs.extend(importlib.import_module(f"hermes.cli.table.{module}").NODES)
    paths: list[Row] = []
    flags: list[Row] = []
    for spec in specs:
        if spec.handler is None and spec.path:
            continue
        name = " ".join(("hermes", *spec.path))
        where = spec.handler or "hermes.cli.commands.chat:main"
        paths.append(Row("cli", name, str(spec.help or ""), where))
        for arg in spec.arguments:
            if isinstance(arg, Arg):
                options = dict(arg.options)
                label = options.get("help")
                flags.append(Row("cli-flags", f"{name} {_arg_id(arg.flags, options)}",
                                 label if isinstance(label, str) else "", where))
    return tuple(paths), tuple(flags)


def rewrite_rows(repo: Path) -> list[Row]:
    return list(_table()[0])


def rewrite_flag_rows(repo: Path) -> list[Row]:
    return list(_table()[1])


def owner_of(row: Row) -> str:
    words = row.id.split()
    if len(words) < 2 or words[1].startswith(("-", "<")):
        return "cli"
    return OWNERS.get(words[1], "cli")


# No mechanical proofs: comparison tests take their argv from data files, so `proofs.toml` maps them.
SURFACES = (
    Surface("cli", "cli", main_rows, rewrite_rows, owner_of=owner_of),
    Surface("cli-flags", "cli", main_flag_rows, rewrite_flag_rows, owner_of=owner_of),
)

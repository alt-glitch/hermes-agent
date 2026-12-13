"""`/disk-cleanup`: status, dry-run, quick, deep, track, forget."""

from collections.abc import Callable, Mapping

from hermes_plugin import CommandCall

from .cleanup import CATEGORIES, Profile, fmt_size, format_status

HELP = """\
/disk-cleanup — ephemeral-file cleanup

Subcommands:
  status                     Per-category breakdown + top-10 largest
  dry-run                    Preview what quick/deep would delete
  quick                      Run safe cleanup now (no prompts)
  deep                       Run quick, then list items that need prompts
  track <path> <category>    Manually add a path to tracking
  forget <path>              Stop tracking a path (does not delete)

Categories: temp | test | research | download | chrome-profile | cron-output | other

All operations are scoped to HERMES_HOME and /tmp/hermes-*.
Test files are auto-tracked on write_file / terminal and auto-cleaned at session end.
"""


def _summary(summary: Mapping) -> str:
    text = (f"[disk-cleanup] Cleaned {summary['deleted']} files + {summary['empty_dirs']} empty dirs, "
            f"freed {fmt_size(summary['freed'])}.")
    if summary.get("errors"):
        text += f"\n  {len(summary['errors'])} error(s); see cleanup.log."
    return text


def _items(header: str, items: list[dict], indent: str) -> list[str]:
    size = fmt_size(sum(item["size"] for item in items))
    return [header.format(n=len(items), size=size)] + [f"{indent}[{i['category']}] {i['path']}" for i in items]


def _dry_run(profile: Profile, argv: list[str]) -> str:
    automatic, asks = profile.dry_run()
    lines = ["Dry-run preview (nothing deleted):"]
    lines += _items("  Auto-delete : {n} files ({size})", automatic, "    ")
    lines += _items("  Needs prompt: {n} files ({size})", asks, "    ")
    lines.append(f"\n  Total potential: {fmt_size(sum(i['size'] for i in automatic + asks))}")
    return "\n".join(lines)


def _deep(profile: Profile, argv: list[str]) -> str:
    """A chat cannot ask per file: what quick cleaned, then what needs a person."""
    done = profile.quick()
    _, asks = profile.dry_run()
    lines = [_summary(done)]
    if asks:
        lines += _items("\n{n} item(s) need confirmation ({size}):", asks, "  ")
        lines.append("\nRun `/disk-cleanup forget <path>` to skip, or delete manually via terminal.")
    return "\n".join(lines)


def _track(profile: Profile, argv: list[str]) -> str:
    if len(argv) < 3:
        return "Usage: /disk-cleanup track <path> <category>"
    path, category = argv[1], argv[2]
    if category not in CATEGORIES:
        return f"Unknown category '{category}'. Allowed: {sorted(CATEGORIES)}"
    if profile.track(path, category):
        return f"Tracked {path} as '{category}'."
    return f"Not tracked (already present, missing, or outside HERMES_HOME): {path}"


def _forget(profile: Profile, argv: list[str]) -> str:
    if len(argv) < 2:
        return "Usage: /disk-cleanup forget <path>"
    count = profile.forget(argv[1])
    if not count:
        return f"Not found in tracking: {argv[1]}"
    return f"Removed {count} tracking entr{'y' if count == 1 else 'ies'} for {argv[1]}."


SUBCOMMANDS: Mapping[str, Callable[[Profile, list[str]], str]] = {
    "status": lambda profile, argv: format_status(profile.status()),
    "dry-run": _dry_run,
    "quick": lambda profile, argv: _summary(profile.quick()),
    "deep": _deep,
    "track": _track,
    "forget": _forget,
}


def disk_cleanup(call: CommandCall) -> str:
    argv = call.args.strip().split()
    if not argv or argv[0] in {"help", "-h", "--help"}:
        return HELP
    handler = SUBCOMMANDS.get(argv[0])
    if handler is None:
        return f"Unknown subcommand: {argv[0]}\n\n{HELP}"
    home = call.plugin.home
    try:
        return handler(Profile(home), argv)
    except FileNotFoundError as error:
        if home.exists():
            raise
        return (f"Profile '{home.name}' no longer exists; disk-cleanup stopped (files it already removed stay "
                f"removed). {error}")

"""Argument normalizers and validations, worded as `main` words them. Each returns the normalized
value or raises `ValueError` (the caller answers with its message), or returns a refusal string."""

from collections.abc import Mapping
from pathlib import Path

from hermes.core import clock, paths
from hermes.core.home import Home, InvalidProfileName, ProfileId, ProfileState
from hermes.core.json import JsonArray

MAX_GRACE_MINUTES = 24 * 60


def optional_text(value: object) -> str | None:
    return None if value is None else str(value).strip() or None


def str_list(items: object) -> list[str]:
    if items is None:
        return []
    seq = items if isinstance(items, (list, tuple)) else [items]  # a lone number was a TypeError before the types
    return [s for s in (str(i).strip() for i in seq) if s]


def deliver_param(value: object) -> str | None:
    """`deliver` as one comma string; a list (MCP clients send one) is joined."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        return ",".join(str_list(value)) or None
    return str(value).strip() or None


def repeat_times(value: object) -> int | None:
    """None is forever; `once` is 1; 0 and negatives are forever."""
    if value is None:
        return None
    if isinstance(value, str):
        word = value.strip().lower()
        if word in ("forever", "infinite", "inf", "none", ""):
            return None
        if word in ("once", "one", "1x"):
            return 1
        try:
            value = int(word)
        except ValueError:
            raise ValueError(f"Invalid repeat value {value!r}: use an integer, 'forever', or 'once'.") from None
    if not isinstance(value, (int, float)):
        raise ValueError(f"Invalid repeat value {value!r}: use an integer, 'forever', or 'once'.")
    return None if value <= 0 else int(value)


def timezone(value: object) -> str | None:
    """The canonical IANA key; None for unset."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"timezone must be an IANA name such as 'Asia/Hong_Kong', not {type(value).__name__}.")
    if not (name := value.strip()):
        return None
    try:
        return clock.named_zone(name).key
    except clock.UnknownZone:
        raise ValueError(f"Unknown timezone {name!r}. Use an IANA key from `zoneinfo.available_timezones()`, "
                         "e.g. 'Asia/Hong_Kong'.") from None


def grace_minutes(value: object) -> int | None:
    """0 is a real value (never catch up), so it is never read as unset."""
    if value is None:
        return None
    wrong = ValueError(f"grace_minutes must be a whole number of minutes, not {value!r}.")
    if isinstance(value, bool):
        raise ValueError("grace_minutes must be a whole number of minutes (0 = never catch up), not a boolean.")
    if isinstance(value, str):
        if not value.strip():
            return None
        if not value.strip().lstrip("+-").isdigit():
            raise wrong
    if not isinstance(value, (int, float, str)):
        raise wrong
    try:
        minutes = int(value)
    except (TypeError, ValueError):
        raise wrong from None
    if isinstance(value, float) and value != minutes:
        raise wrong
    if not 0 <= minutes <= MAX_GRACE_MINUTES:
        raise ValueError(f"grace_minutes must be between 0 and {MAX_GRACE_MINUTES} (0 = never catch up), "
                         f"got {minutes}.")
    return minutes


def tristate(value: object, name: str, hint: str) -> bool | None:
    if value is None or isinstance(value, bool):
        return value
    raise ValueError(f"{name} must be true, false, or null ({hint}).")


def toolsets(value: object) -> JsonArray | None:
    """[] is an explicit empty allowlist and stays []; None is no restriction."""
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError("enabled_toolsets must be a list of toolset names (or [] for none).")
    return [str(t).strip() for t in value if str(t).strip()]


def workdir(value: object, environ: Mapping[str, str]) -> str | None:
    if value is None or not (raw := str(value).strip()):
        return None
    expanded = Path(paths.expand_user(raw, environ))
    if not expanded.is_absolute():
        raise ValueError(f"Cron workdir must be an absolute path (got {raw!r}). Cron jobs run detached from any "
                         "shell cwd, so relative paths are ambiguous.")
    resolved = expanded.resolve()
    if not resolved.exists():
        raise ValueError(f"Cron workdir does not exist: {resolved}")
    if not resolved.is_dir():
        raise ValueError(f"Cron workdir is not a directory: {resolved}")
    return str(resolved)


def script_path(script: str, home: Home) -> str | None:
    """Scripts live under `<home>/scripts/`: an absolute, `~` or escaping path is refused."""
    raw, scripts = script.strip(), home.path / "scripts"
    if not raw:
        return None
    if raw.startswith(("/", "~")) or (len(raw) >= 2 and raw[1] == ":"):
        return (f"Script path must be relative to {scripts}/. Got absolute or home-relative path: {raw!r}. "
                f"Place scripts in {scripts}/ and use just the filename.")
    home.mkdir("scripts")
    if not paths.is_within(scripts / raw, scripts):
        return f"Script path escapes the scripts directory via traversal: {raw!r}"
    if not (scripts / raw).is_file():
        return f"Script file not found: {scripts / raw}. Create it in {scripts}/ first."
    return None


def bot_chat(deliver: str | None, home: Home) -> str | None:
    """`bot-chat:<profile>` reaches a profile on this machine only."""
    for part in (deliver or "").split(","):
        part = part.strip()
        if not part.lower().startswith("bot-chat:"):
            continue
        name = part[len("bot-chat:"):].strip()
        if not name:
            continue
        try:
            profile = ProfileId.parse(name)
        except InvalidProfileName:
            return f"invalid bot-chat profile name '{name}'"
        if not profile.is_default and home.store.state(profile) is not ProfileState.LIVE:
            return (f"bot-chat delivery profile '{name}' not found on this gateway's machine. Bot Chat delivery is "
                    "machine-local — use a profile that exists here (hermes profile list), or omit the name "
                    "(deliver='bot-chat') for the job's own profile.")
    return None


def inbox_for_script(no_agent: bool, *delivers: str | None) -> str | None:
    if no_agent and any(p.strip().lower() == "inbox" for d in delivers for p in str(d or "").split(",")):
        return ("deliver 'inbox' needs an agent run: a no_agent (script-only) job writes no run session for the "
                "Inbox to file, so every fire would fail delivery. Use 'local', 'origin' or a platform target "
                "instead.")
    return None


def mode(monitor_script: object, monitor_url: object, no_agent: bool, script: object) -> None:
    if monitor_script and monitor_url:
        raise ValueError("monitor_script and monitor_url are mutually exclusive — a job can only have one monitor "
                         "source.")
    if (monitor_script or monitor_url) and no_agent:
        raise ValueError("monitor_script/monitor_url cannot be combined with no_agent=True — the whole point of a "
                         "monitor job is to suppress or wake the AGENT based on source changes. Use a plain no_agent "
                         "script job instead.")
    if no_agent and not script:
        raise ValueError("no_agent=True requires a script — with no agent and no script there is nothing for the "
                         "job to run.")


def schedule_knobs(kind: object, zone: object, grace: object) -> None:
    timezone(zone)
    if grace_minutes(grace) is not None and kind != "cron":
        raise ValueError(f"grace_minutes only applies to cron schedules (a fixed wall clock that can be missed); "
                         f"this job's schedule kind is {kind!r}.")


def continuity(refs: object, on: bool) -> list[str] | None:
    """`self` in the refs iff *on*; other refs untouched."""
    out = str_list(refs)
    has_self = any(r.lower() == "self" for r in out)
    if on and not has_self:
        out.append("self")
    elif not on and has_self:
        out = [r for r in out if r.lower() != "self"]
    return out or None

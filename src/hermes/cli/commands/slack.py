"""Generate a Slack Socket Mode manifest from this profile's messaging commands."""

import json
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.commands.config import effective
from hermes.core.fs import atomic_write
from hermes.core.i18n import Strings
from hermes.slash import registry

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.slack import Manifest
    from hermes.slash import SlashCommand

# Slack reserves its built-ins. Leave infrequent lookups behind /hermes so interactive
# commands have room in the 50 slots. Canonical names take precedence over aliases.
_RESERVED = frozenset(["me", "status", "away", "dnd", "shrug", "remind", "msg", "feed", "who", "collapse", "expand",
                       "leave", "join", "open", "search", "topic", "mute", "pro", "shortcuts"])
_SUBCOMMANDS = frozenset(["billing", "moa", "debug", "init", "version", "diff", "update", "refine", "review",
                          "pause", "whoami", "platforms", "insights", "login", "discard", "autoprune"])
_URL = "https://hermes-agent.local/slack/commands"


def _commands(entries: tuple[SlashCommand, ...], t: Strings) -> list[dict[str, object]]:
    options = [(entry.name, entry.describe(t), entry.args) for entry in entries]
    options.extend((alias, t("slash.shared.slack_alias_for", name=entry.name, description=entry.describe(t)),
                    entry.args) for entry in entries for alias in entry.aliases)
    rows: list[dict[str, object]] = []
    used: set[str] = set(_RESERVED | _SUBCOMMANDS)
    for name, description, usage in [("hermes", t("slash.hermes.description"), "[subcommand] [args]"), *options]:
        slug = re.sub("[^a-z0-9_-]", "", name.lower()).strip("-_")[:32]
        if not slug or slug in used:
            continue
        used.add(slug)
        row: dict[str, object] = {"command": "/" + slug, "description": description[:140],
                                  "should_escape": False, "url": _URL}
        if usage:
            row["usage_hint"] = usage[:100]
        rows.append(row)
        if len(rows) == 50:
            break
    return rows


def _long_description(args: Manifest) -> str | None:
    text = args.long_description
    if args.slashes_only and (text is not None or args.long_description_file is not None):
        raise ValueError("long description options cannot be used with --slashes-only")
    if args.long_description_file is not None:
        try:
            text = Path(args.long_description_file).expanduser().read_text(encoding="utf-8-sig", newline="")
        except (OSError, UnicodeError, RuntimeError) as error:
            raise ValueError(f"cannot read long description from {args.long_description_file} ({error})") from None
    if text is not None and not 175 <= len(text) <= 4000:
        bound = "at least 175" if len(text) < 175 else "at most 4000"
        raise ValueError(f"long description must be {bound} characters (got {len(text)})")
    return text


def _document(args: Manifest, rows: list[dict[str, object]], long: str | None) -> dict[str, object]:
    name = args.name or "Hermes"
    display = {"name": name[:35], "description": (args.description or "Your Hermes agent on Slack")[:140],
               "background_color": "#1a1a2e"}
    if long is not None:
        display["long_description"] = long
    scopes = ["app_mentions:read", "channels:history", "channels:read", "chat:write", "commands", "files:read",
              "files:write", "groups:history", "groups:read", "im:history", "im:read", "im:write", "mpim:history",
              "mpim:read", "reactions:read", "users:read"]
    events = ["app_mention", "message.channels", "message.groups", "message.im", "message.mpim",
              "reaction_added", "reaction_removed"]
    features: dict[str, object] = {
        "app_home": {"home_tab_enabled": False, "messages_tab_enabled": True, "messages_tab_read_only_enabled": False},
        "bot_user": {"display_name": name[:80], "always_online": True}, "slash_commands": rows,
    }
    if not args.no_assistant:
        scopes.append("assistant:write")
        if args.agent_view:
            features["agent_view"] = {"agent_description": "Chat with Hermes in Slack Messages."}
            events.extend(("app_context_changed", "app_home_opened"))
        else:
            features["assistant_view"] = {"assistant_description": "Chat with Hermes in threads and DMs."}
            events.extend(("assistant_thread_context_changed", "assistant_thread_started"))
    return {
        "_metadata": {"major_version": 1, "minor_version": 1}, "display_information": display,
        "features": features, "oauth_config": {"scopes": {"bot": sorted(scopes)}},
        "settings": {"event_subscriptions": {"bot_events": sorted(events)}, "interactivity": {"is_enabled": True},
                     "org_deploy_enabled": False, "socket_mode_enabled": True, "token_rotation_enabled": False},
    }


def manifest(ctx: Context[Manifest]) -> int:
    try:
        args = ctx.args
        long = _long_description(args)
        config = effective.config(ctx, "hermes slack manifest")
        labels = Strings.for_profile(ctx.home.path, config.data, ctx.environ)
        rows = _commands(registry().gateway(config.user), labels)
        payload = json.dumps(rows if args.slashes_only else _document(args, rows, long), indent=2, ensure_ascii=False)
        if args.write is None:
            print(payload)
            return 0
        path = Path(args.write).expanduser() if isinstance(args.write, str) else ctx.home / "slack-manifest.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, payload + "\n")
        print(f"Slack manifest written to {path}", file=sys.stderr)
        print("Open https://api.slack.com/apps and paste it under Features → App Manifest. Save and reinstall "
              "if prompted. Enable Socket Mode and configure both the bot and app tokens in Hermes.", file=sys.stderr)
        return 0
    except (ValueError, OSError, RuntimeError) as error:
        print(f"hermes slack manifest failed ({error})", file=sys.stderr)
        return 2


def usage(ctx: Context) -> int:
    print("Run hermes slack manifest -h for manifest options.", file=sys.stderr)
    return 1

"""The new code's bundled skills, synced into every profile inside `hermes update` (`main`'s
`_print_bundled_skills_sync_report` and `_sync_profiles_after_update`, update_cmd_maint.py).

`main` syncs the invoking profile with a report (new, updated, kept because the person edited them, removed
from the manifest, moved), then every profile with one status line each, then seeds the placeholder `.env` of
any named profile that has none (#44792; never a copy of the default's: secrets are per profile). The
gateway, the RPC server and the terminal would each sync their own home at their next start anyway; inside
the update every profile gets the new skills at once and the person sees what changed. The updater runs it
as the new launcher's hidden `hermes update --sync-skills` (the old process would sync the old skills).

Best effort, as `main`'s: a profile whose sync fails is said and the next goes on; it never fails the update.
"""

from collections.abc import Callable, Mapping
from pathlib import Path

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.home import Home, ProfileId
from hermes.core.profiles.clone import PLACEHOLDER_ENV
from hermes.tools.knowledge.skills import ensure_bundled
from hermes.tools.knowledge.skills.sync import SyncResult

Say = Callable[[str], None]


def every_profile(home: Home, environ: Mapping[str, str], say: Say) -> int:
    """The invoking profile's sync with its report, then every profile's status, then the `.env` backfill."""
    say("")
    say("→ Syncing bundled skills...")
    try:
        result = _sync(home, environ)
    except (OSError, ValueError) as error:  # ValueError: a file that is not UTF-8 (UnicodeDecodeError)
        say(f"  ⚠ Skills sync during update failed: {error}")
    else:
        _report(result, say)
    store = home.store
    try:
        profiles = [("default", store.home(ProfileId.DEFAULT)), *((p.name, store.home(p)) for p in store.profiles())]
    except OSError:  # `profiles/` cannot be listed: `main` skips the per-profile pass whole
        return 0
    say("")
    say("→ Syncing bundled skills to all profiles...")
    for name, profile in profiles:
        try:
            say(f"  {name}: {_status(_sync(profile, environ))}")
        except (OSError, ValueError):  # `main` syncs each in a child; a failed child is "sync failed"
            say(f"  {name}: sync failed")
    seeded = [name for name, profile in profiles[1:] if _seed_env(profile.path)]
    if seeded:
        say("")
        say(f"→ Seeded .env for {len(seeded)} profile(s) (empty placeholder): {', '.join(seeded)}")
    return 0


def _sync(home: Home, environ: Mapping[str, str]) -> SyncResult:
    """The config is read only for `skills.external_dirs`: one no parser reads syncs without them, as `main`'s."""
    try:
        config = ConfigStore(home.path).load(lookup=environ.get)
    except Unreadable:
        config = None
    return ensure_bundled(home, config=config, environ=environ)


def _report(result: SyncResult, say: Say) -> None:
    if result.copied:
        say(f"  + {len(result.copied)} new: {', '.join(result.copied)}")
    if result.updated:
        say(f"  ↑ {len(result.updated)} updated: {', '.join(result.updated)}")
    if result.user_modified:
        say(f"  ~ {len(result.user_modified)} user-modified (kept)")
        say("    → see them: hermes skills list-modified  (diff/reset to resume updates)")
    if result.cleaned:
        say(f"  − {len(result.cleaned)} removed from manifest")  # noqa: RUF001 (main's text)
    if result.relocated:
        say(f"  → {len(result.relocated)} moved to new upstream paths: {', '.join(result.relocated)}")
    if not result.copied and not result.updated:
        say("  ✓ Skills are up to date")


def _status(result: SyncResult) -> str:
    if result.essential_only:
        return "opted out (--no-skills)"
    parts = [f"{mark}{len(names)} {word}" for mark, names, word in (("+", result.copied, "new"),
                                                                    ("↑", result.updated, "updated"),
                                                                    ("~", result.user_modified, "user-modified"))
             if names]
    return ", ".join(parts) if parts else "up to date"


def _seed_env(profile: Path) -> bool:
    """`main`'s `backfill_profile_envs`: the placeholder `.env` (mode 0600), never over an existing file."""
    path = profile / ".env"
    try:
        with path.open("x", encoding="utf-8") as created:
            created.write(PLACEHOLDER_ENV)
        path.chmod(0o600)
    except OSError:
        return False
    return True

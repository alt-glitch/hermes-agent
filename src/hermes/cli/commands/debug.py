"""`hermes debug [share|delete]`: support diagnostics (`main`'s `hermes_cli/debug.py`), over
`hermes.services.diagnostics`.

Every form first sweeps the queue of paste.rs pastes whose six hours are up (offline, nothing happens). `share`
shows what leaves the machine and asks before anything does: without a terminal it needs `--yes`. The public paste
is the allowlisted summary; `--local` prints the full report here and sends nothing; `--nous` sends the full,
redacted report to private Nous storage.
"""

import contextlib
import io
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING

from hermes.cli.commands import dump
from hermes.cli.commands.config import effective
from hermes.cli.context import Context
from hermes.services import diagnostics, install

if TYPE_CHECKING:
    from hermes.cli.table.debug import Delete, Share

USAGE = """\
Usage: hermes debug <command>

Commands:
  share    Upload an allowlisted debug summary to a public paste (full logs: --nous)
  delete   Delete a previously uploaded paste

Options (share):
  --lines N    Log lines per file in the --nous / --local report (default: 200)
  --expire N   dpaste.com fallback retention in days (default: 1)
  --local      Print report locally instead of uploading
  --nous       Upload to Nous-internal storage (private, staff-only,
               auto-deletes in 14 days) instead of a public paste
  --no-redact  Disable secret redaction of --nous / --local logs (default: redact)

Options (delete):
  <url> ...    One or more paste URLs to delete"""
# The full logs `--local` prints after the report, with their headings.
LOCAL_LOGS = (("FULL agent.log", "agent.log"), ("FULL gateway.log", "gateway.log"), ("FULL gui.log", "gui.log"),
              ("FULL desktop.log", "desktop.log"), ("FULL update.log", "update.log"),
              ("FULL desktop-update-handoff.log", "desktop-update-handoff.log"))


def main(ctx: Context[object]) -> int:
    """Bare `hermes debug`: the sweep, then the usage."""
    diagnostics.sweep(ctx.home, ctx.environ)
    print(USAGE)
    return 0


def delete(ctx: Context[Delete]) -> int:
    diagnostics.sweep(ctx.home, ctx.environ)
    urls = ctx.args.urls
    if not urls:
        print("Usage: hermes debug delete <url> [<url> ...]\n"
              "  Deletes paste.rs pastes uploaded by 'hermes debug share'.")
        return 0
    client = diagnostics.opener(ctx.environ)
    for url in urls:
        try:
            if diagnostics.delete_paste(client, url):
                print(f"  ✓ Deleted: {url}")
            else:
                print(f"  ✗ Failed to delete: {diagnostics.redact(url)} (unexpected response)")
        except ValueError as error:
            print(f"  ✗ {diagnostics.redact(error)}")
        except OSError as error:
            print(f"  ✗ Could not delete {diagnostics.redact(url)}: {diagnostics.redact(error)}")
    return 0


def share(ctx: Context[Share]) -> int:
    args = ctx.args
    diagnostics.sweep(ctx.home, ctx.environ)
    scrub = not args.no_redact
    if args.local:
        print("Collecting debug report...")
        files = diagnostics.bundle(ctx.home, _dump(ctx, scrub), args.lines, scrub=scrub)
        print(files["report"])
        for title, label in LOCAL_LOGS:
            if body := files.get(label):
                print(f"\n\n{'=' * 60}\n{title}\n{'=' * 60}\n")
                print(body)
        return 0
    if args.nous:
        return _nous(ctx, scrub)
    print(diagnostics.PRIVACY_NOTICE)
    if not scrub:
        print("Note: --no-redact only affects --nous; the public summary never carries log text.\n")
    if (refused := _confirm(args.yes)) is not None:
        return refused
    print("Collecting debug summary...\nUploading...")
    environ = effective.secrets(ctx)
    try:
        url = diagnostics.share(ctx.home, _version(ctx), environ, lines=args.lines, expiry_days=args.expire)
    except RuntimeError as error:
        print(f"\nUpload failed: {diagnostics.redact(error)}", file=sys.stderr)
        print("\nRun `hermes debug share --local` to print the report instead.\n")
        return 1
    print("\nDebug summary uploaded:")
    print(f"  Report  {url}")
    hours = diagnostics.AUTO_DELETE_SECONDS // 3600
    if diagnostics.is_dpaste(url):
        print(f"\n⏱  paste.rs pastes will auto-delete in {hours} hours.")
        print(f"⚠️  1 of 1 upload(s) fell back to dpaste.com: those pastes stay public for {args.expire} day(s) and "
              "CANNOT be deleted with `hermes debug delete`.\n\nShare these links with the Hermes team for support.")
    else:
        print(f"\n⏱  Pastes will auto-delete in {hours} hours.\nTo delete now:  hermes debug delete <url>\n"
              "\nShare these links with the Hermes team for support.")
    print(diagnostics.FULL_LOGS_HINT)
    return 0


def _nous(ctx: Context[Share], scrub: bool) -> int:
    """`--nous`: the full report gzipped into `main`'s envelope, put to Nous storage."""
    print(diagnostics.NOUS_NOTICE)
    if (refused := _confirm(ctx.args.yes)) is not None:
        return refused
    if not scrub:
        print("⚠️  --no-redact is set: secrets in your logs will NOT be redacted before upload.\n")
    print("Collecting debug report...")
    files = diagnostics.bundle(ctx.home, _dump(ctx, scrub), ctx.args.lines, scrub=scrub)
    print("Uploading to Nous diagnostics storage...")
    environ = effective.secrets(ctx)
    try:
        answer = diagnostics.share_to_nous(diagnostics.opener(environ), diagnostics.nous_envelope(
            files, scrubbed=scrub), environ)
    except (OSError, ValueError, RuntimeError) as error:
        cause = (diagnostics.edge_block(error)
                 or "The Nous diagnostics service may be unavailable or not yet provisioned")
        print(f"\nNous upload failed: {diagnostics.redact(error)}\n\n{cause}.\n"
              "Run `hermes debug share --local` to print the report instead, "
              "or `hermes debug share` to upload to a public paste service.\n", file=sys.stderr)
        return 1
    view = answer.get("viewUrl") or answer.get("view_url")
    expires = answer.get("expiresAt") or answer.get("expires_at")
    print("\nDebug bundle uploaded to Nous (private):")
    print(f"  View URL  {view}" if view else f"  (no view URL returned; upload id: {answer.get('id', '?')})")
    print(f"\n⏱  Auto-deletes at {expires} (14-day retention)." if expires
          else "\n⏱  Auto-deletes after 14 days.")
    print("\nShare this private link with the Nous team — only Nous staff "
          "(via Google login) can open it.\n"
          "\nPick up the discussion in:\n"
          "  GitHub Issues        https://github.com/NousResearch/hermes-agent/issues\n"
          "  Nous Portal Support  https://portal.nousresearch.com/help\n"
          "  Discord              https://discord.gg/NousResearch")
    return 0


def _confirm(yes: bool) -> int | None:
    """None to go on. `--yes` goes on unasked; without a terminal there is nobody to ask, so it refuses (1);
    otherwise [y/N], and anything but yes is "Aborted." (0)."""
    if yes:
        return None
    if not sys.stdin.isatty():
        print("ERROR: Non-interactive mode requires --yes to confirm upload.\n"
              "       This prevents accidental exposure of personal data.\n"
              "       Use --local to view the report without uploading.", file=sys.stderr)
        return 1
    try:
        answer = input("Upload debug report? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer in ("y", "yes"):
        return None
    print("Aborted.")
    return 0


def _dump(ctx: Context[Share], scrub: bool) -> str:
    """`hermes dump`'s text, force-redacted unless *scrub* is off (it quotes config values)."""
    capture = io.StringIO()
    with contextlib.redirect_stdout(capture):
        dump.main(Context(ctx.invocation, ctx.home, ctx.environ, SimpleNamespace(show_keys=False),
                          ctx.config_ignored))
    text = capture.getvalue()
    return diagnostics.redact(text) if scrub else text


def _version(ctx: Context[object]) -> str:
    facts, _stamp = install.read(install.executing_root(), ctx.home, ctx.environ)
    return install.version(facts)[0]

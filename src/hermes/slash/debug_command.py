"""`/debug`: support diagnostics, and nothing leaves the machine without the word `upload` (`main` #94876).

The terminal UI and the desktop answer as `main`'s terminal UI did (`hermes_cli.debug.run_debug_slash`, run by its
private CLI): bare `/debug`, `/debug nous` or any other words show the privacy notice and upload nothing;
`/debug upload` is the consent for the public summary, `/debug nous upload` for private Nous storage, and
`/debug local` prints the report here. Those three are `hermes debug share --yes [--nous|--local]` for this
profile, so the CLI's words are the answer, a failed upload's included (`main`'s worker died on that `sys.exit`).

A chat answers as `main`'s gateway (`_handle_debug_command`): the chat form of the notice; `/debug upload` sends
only the allowlisted public summary; `local` cannot keep a report on the machine from a chat and `nous` is not
offered there, so both are refused in words and nothing is sent. A chat command runs off the gateway's loop
(`chat_commands`), so the upload may block.
"""

from hermes.services import diagnostics, install
from hermes.slash.reply import Call, Host, Reply
from hermes.slash.subcommands import RunsHermes

# `main`'s run_debug_slash, after the notice.
NOTHING_UPLOADED = ("Nothing was uploaded. Run `/debug {form}` to upload, or `/debug local` to view the report "
                    "without uploading.")
LOG_LINES = 200   # `main`'s report and summary read this many lines of each log from a slash command


def _consented(words: frozenset[str]) -> bool:
    """`upload` (with `nous` at most) is consent; any other word with it (`/debug do not upload`) is not."""
    return "upload" in words and not words - {"upload", "nous"}


def debug_app(call: Call[RunsHermes]) -> Reply:
    words = frozenset(call.args.lower().split())
    local = "local" in words
    nous = "nous" in words and not local
    if not local and not _consented(words):
        notice = diagnostics.NOUS_NOTICE if nous else diagnostics.PRIVACY_NOTICE
        return Reply.say(f"{notice}\n{NOTHING_UPLOADED.format(form='nous upload' if nous else 'upload')}")
    form = ("--local",) if local else ("--nous",) if nous else ()
    return Reply.say(call.host.hermes("debug", "share", "--yes", *form)[1].rstrip())


def debug_chat(call: Call[Host]) -> Reply:
    t, words = call.host.strings, frozenset(call.args.lower().split())
    if "local" in words:
        # `main` keeps the report on the machine only for its own local platform, which no chat here is.
        return Reply.say(t("gateway.debug.local_refused"))
    if not _consented(words):
        return Reply.say(f"{diagnostics.GATEWAY_NOTICE}\n\n{t('gateway.debug.upload_hint')}")
    if "nous" in words:
        return Reply.say(t("gateway.debug.nous_refused"))
    home, environ = call.host.home, call.host.environ
    version = install.version(install.read(install.executing_root(), home, environ)[0])[0]
    try:
        url = diagnostics.share(home, version, environ, lines=LOG_LINES)
    except RuntimeError as error:
        return Reply.say(t("gateway.debug.upload_failed", error=diagnostics.redact(error)))
    label = t("gateway.debug.report_label")
    # The six-hour line holds only for paste.rs; a dpaste.com paste stays for the notice's fallback window.
    auto_delete = () if diagnostics.is_dpaste(url) else (t("gateway.debug.auto_delete"),)
    return Reply.say("\n".join((diagnostics.GATEWAY_NOTICE, "", t("gateway.debug.header"), "", f"`{label}`  {url}",
                                "", *auto_delete, t("gateway.debug.full_logs_hint"), t("gateway.debug.share_hint"))))

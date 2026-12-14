"""File logging for one `hermes` command, as `main`'s `hermes_logging.setup_logging` does for every subcommand.

The home gets `logs/agent.log` (`logging.level`, `logging.max_size_mb` x `logging.backup_count`) and
`logs/errors.log` (WARNING), plus `gui.log` for the commands that serve the desktop or the dashboard. Records are
masked by the redaction engine (`security.redact_secrets`) before they reach a file. Without this a library
warning in a CLI process (a locked metrics store, a retried request) reached the terminal as a bare line through
Python's last-resort handler, and `hermes logs` found nothing for a profile only the CLI had used.

A file is made by the first record written to it: a command that logs nothing writes nothing to the home (`main`
leaves an empty agent.log and errors.log in every home it runs in; contracts/intended/REASONS.md).
"""

import logging
from collections.abc import Mapping

from hermes.core import log
from hermes.core.config.store import Config, ConfigStore, Unreadable
from hermes.core.config.views import LoggingSection, SecuritySection
from hermes.core.home import Home
from hermes.core.redact import Redactor, RedactPolicy

# `main`'s gui mode: the commands whose failures before dispatch belong in gui.log.
GUI_COMMANDS = frozenset({"dashboard", "serve", "gui", "desktop"})


class RedactingFormatter(log.DisplayNameFormatter):
    """`log.FORMAT`, every line masked as the logs are (`main`'s agent.redact.RedactingFormatter)."""

    def __init__(self, redactor: Redactor) -> None:
        super().__init__(log.FORMAT)
        self.redactor = redactor

    def format(self, record: logging.LogRecord) -> str:
        return str(self.redactor.redact(super().format(record)))


class _Held(logging.Handler):
    """Holds the warnings reading config.yaml raises before its log files exist."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def start(home: Home, environ: Mapping[str, str], command: str | None, *, config_ignored: bool) -> None:
    """Log this process's records to *home*'s files. Settings come from config.yaml unless it is ignored or
    unreadable (then the defaults); a home that cannot hold logs leaves the command running without them, as
    `main`'s best-effort setup does. A warning raised while reading config.yaml is said on the terminal, as before
    any handler existed (`main` reads its config that early too), and then written to the files."""
    root = logging.getLogger()
    unhandled = not root.handlers   # Python's last resort would have printed it
    held = _Held()
    root.addHandler(held)
    try:
        config = Config({}) if config_ignored else ConfigStore(home.path).load(lookup=environ.get)
    except Unreadable:
        config = Config({})
    finally:
        root.removeHandler(held)
    options = config.view(LoggingSection)
    level = logging.getLevelNamesMapping().get(str(options.level).upper(), logging.INFO)
    files = log.log_files("gui" if command in GUI_COMMANDS else None, level=level,
                          max_bytes=(options.max_size_mb or 5) * log.MB, backups=options.backup_count or 3)
    policy = RedactPolicy(enabled=config.view(SecuritySection).redact_secrets)
    try:
        log.setup(home, files, RedactingFormatter(Redactor(policy)), root_level=level, eager=False)
    except OSError:   # a home that cannot hold logs yet: the held warnings go where they would have gone
        logging_to_files = False
    else:
        logging_to_files = True
    for record in held.records:
        if unhandled and logging_to_files:
            print(record.getMessage(), file=log.safe_stderr())
        root.handle(record)

"""File logging for one `hermes` command, as `main`'s `hermes_logging.setup_logging` does for every subcommand.

The home gets `logs/agent.log` (`logging.level`, `logging.max_size_mb` x `logging.backup_count`) and
`logs/errors.log` (WARNING), plus `gui.log` for the commands that serve the desktop or the dashboard. Records are
masked by the redaction engine (`security.redact_secrets`) before they reach a file. Without this a library
warning in a CLI process (a locked metrics store, a retried request) reached the terminal as a bare line through
Python's last-resort handler, and `hermes logs` found nothing for a profile only the CLI had used.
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


def start(home: Home, environ: Mapping[str, str], command: str | None, *, config_ignored: bool) -> None:
    """Log this process's records to *home*'s files. Settings come from config.yaml unless it is ignored or
    unreadable (then the defaults); a home that cannot hold logs leaves the command running without them, as
    `main`'s best-effort setup does."""
    try:
        config = Config({}) if config_ignored else ConfigStore(home.path).load(lookup=environ.get)
    except Unreadable:
        config = Config({})
    options = config.view(LoggingSection)
    level = logging.getLevelNamesMapping().get(str(options.level).upper(), logging.INFO)
    files = log.log_files("gui" if command in GUI_COMMANDS else None, level=level,
                          max_bytes=(options.max_size_mb or 5) * log.MB, backups=options.backup_count or 3)
    policy = RedactPolicy(enabled=config.view(SecuritySection).redact_secrets)
    try:
        log.setup(home, files, RedactingFormatter(Redactor(policy)))
    except OSError:
        return

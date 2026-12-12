"""The long-running gateway process and the profiles, adapters, and workers it hosts."""

import sys

# Both hosts use this interpreter and the installed worker module. -P keeps an untrusted
# task directory off sys.path when launched inside a repository.
KANBAN_WORKER = (sys.executable, "-P", "-u", "-m", "hermes.services.kanban.worker")

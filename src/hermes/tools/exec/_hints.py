"""One short recovery hint for a failed command, from its output's first 4000 characters (first
pattern wins, ordered by how often each shows up)."""
from __future__ import annotations

import re

_SCAN = 4000
_MISSING = {
    "python": "This system has no bare `python` — use `python3`, or the project venv's interpreter "
              "(e.g. .venv/bin/python).",
    "pip": "This system has no bare `pip` — use `pip3`, `python3 -m pip`, or the project venv's pip "
           "(e.g. .venv/bin/pip)."}
_OUTPUT_HINTS: tuple[tuple[re.Pattern[str], str | None], ...] = (
    (re.compile(r'Unknown JSON field: "?(\w+)'),
     "The installed gh does not support the JSON field '{0}'. The valid field list is printed in the output above — "
     "retry using only fields from that list."),
    (re.compile(r"^CONFLICT |Automatic merge failed|needs merge", re.MULTILINE),
     "Git merge conflict. Do not retry this command. Resolve the conflicted files listed above (edit, then `git add`), "
     "then continue (`git rebase --continue` / commit the merge) — or abort with `--abort`."),
    (re.compile(r"(?:bash: line \d+: |bash: |sh: \d*:? ?)?([\w.+-]+): command not found"), None),
    (re.compile(r"(?:ModuleNotFoundError|ImportError): No module named '?([\w.]+)"),
     "Python cannot import '{0}'. Most often the wrong interpreter is running: activate the project venv (e.g. "
     "`source .venv/bin/activate`) or invoke its python directly. Only pip install if the package is genuinely absent "
     "from that venv."),
    (re.compile(r"(?:fatal|error):.*?'([^']+)' already exists"),
     "'{0}' already exists — retrying unchanged will keep failing. Reuse it, choose another name, or delete it first "
     "if it is genuinely stale."),
    (re.compile(r"API rate limit|was submitted too quickly"),
     "GitHub API rate limit hit — immediate retries will keep failing. Continue with other work and retry this "
     "operation later."),
    (re.compile(r"Permission denied|EACCES"),
     "Permission denied. Check ownership/mode of the target path (`ls -la`); prefer a user-writable location. Only "
     "escalate to sudo if the task genuinely requires it."))
_EXIT_HINTS = {
    126: "Exit 126: the file was found but is not executable — `chmod +x` it or invoke it via its interpreter "
         "(e.g. `bash script.sh`).",
    124: "Exit 124: the command hit its timeout. Raise timeout= (foreground max 600s) or run it with background=true "
         "and notify_on_complete=true."}
_CD_FAILURE = re.compile(r"(?:[A-Za-z]:)?[^:\n]*: (?:[^:\n]+ \d+ ?: )?cd: (.+): ([^:\n]+)")
def _missing_command(name: str) -> str:
    return _MISSING.get(name) or (f"`{name}` is not installed or not on PATH. Verify with `which {name}`; "
                                  "install it or use an absolute path instead of retrying the same command.")


def failure(exit_code: int, output: str) -> str | None:
    """The hint for a failed command (exit code not 0), else None."""
    if exit_code == 126:
        last = output[-_SCAN:].rstrip().rsplit("\n", 1)[-1]
        if m := _CD_FAILURE.fullmatch(last):
            return (f"The command never ran: Hermes could not enter its working directory {m.group(1)} "
                    f"({m.group(2)}) before running it, so a `cd` inside the command cannot help. Pass `workdir` set "
                    "to an accessible directory (on each call while this one stays unusable).")
    window = output[:_SCAN]
    for pattern, message in _OUTPUT_HINTS if window else ():
        if m := pattern.search(window):
            return _missing_command(m.group(1)) if message is None else message.format(*m.groups())
    return _EXIT_HINTS.get(exit_code)

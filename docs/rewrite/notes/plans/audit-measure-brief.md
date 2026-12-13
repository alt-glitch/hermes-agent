# Helper brief: the operator's three test measurements on two packages (audit lead's helper)

You measure; you do not fix. The rewrite of Hermes lives at `/home/dev/workspaces/hermes-agent`
(branch `rewrite/first-principles`, Python package `hermes` under `src/`). The original is called `main`;
its checkout with full history is `/home/dev/workspaces/_refs/hermes-baseline` (read-only, never edit it).

Make your own worktree: `/home/dev/workspaces/_refs/mkwt.sh audit-measure` (gives
`/home/dev/workspaces/_refs/wt2/audit-measure`, branch `rw/audit-measure`, and a wrapper
`/home/dev/workspaces/_refs/wt2/audit-measure.sh` that runs a command in its environment). You may edit
product code there ONLY temporarily, to revert a behaviour for measurement (a), and must restore it
(`git checkout -- <file>`) after each one. Commit nothing to product code. Scratch and evidence go under
`/home/dev/workspaces/_refs/tmp/audit/measure/`. Write your results to
`/home/dev/workspaces/_refs/notes/plans/audit-measure.md` as you go (each measurement the moment it is done;
the machine and the account's usage window have killed agents mid-work before).

The two packages: **`hermes.cron`** (`src/hermes/cron/`; also the cron tool under `src/hermes/tools/` if that is
where the job store, the prompt scan and the schedule parsing live: check) and **`hermes.core`** (`src/hermes/core/`,
the kernel: home and profile paths, files and locks, config, redaction, ...). "The package's tests" means the
files under `tests/property/`, `tests/integration/`, `tests/e2e/` whose subject is that package (find them by
what they import, not only by their name: `tests/*/test_core_tools_*.py` are about tools, not core;
`tests/property/test_cron_*.py`, `tests/integration/test_cron_*.py`, `tests/integration/test_store_cron.py`
are about cron). List the files you chose. Leave `tests/differential/` out of (b) and (c) unless a test there is
the only one reaching a behaviour (it needs `HERMES_MAIN`; see below).

Run tests with the wrapper: `/home/dev/workspaces/_refs/wt2/audit-measure.sh .venv/bin/python -m pytest -q -p no:randomly <files>`.
Differential tests need `HERMES_MAIN=/home/dev/workspaces/_refs/hermes-baseline` and
`HERMES_BASELINE` as `scripts/test/shards.py` sets it (read that script).

## (a) Fix-commit replay, per package (the operator's standard 1)

From `main`'s last 90 days (`git -C /home/dev/workspaces/_refs/hermes-baseline log --since=2026-09-12 -i --grep='^fix'
-- cron/` for cron; for core: the original's equivalents of the kernel, e.g. `hermes_constants.py`, `hermes_cli/config.py`,
`hermes_cli/profiles.py`, `agent/redact.py`, `utils/`, `hermes_time.py`, find them by the behaviour), pick
**five distinct behavioural fix commits per package**, at least one a fault path (an error, a crash, a
partial write, a timeout) and at least one a security guard (redaction, path containment / symlink escape,
permission, prompt-injection scan). Prefer commits whose behaviour the rewrite claims to have (read the
rewrite's code first; a fix for a feature the rewrite does not have is not a candidate: say so and pick another).
For each: read the commit (`git show`), find the code in the rewrite that carries the same behaviour, revert
that behaviour by the smallest edit (make the rewrite do what `main` did before the fix), run the package's
tests (and any other test file that obviously targets it), record whether something goes RED and which test,
then restore. Record per commit: SHA, one-line behaviour, fault/security/other, the rewrite file:line you
changed and the edit, RED or GREEN, failing test ids. A GREEN is a finding (an unguarded behaviour), not a
failure of yours.

## (b) Branch coverage (standard 2)

Install coverage outside the project's dependencies:
`UV_CACHE_DIR=/home/dev/workspaces/_refs/uv-cache uv pip install --target /home/dev/workspaces/_refs/tmp/audit/covlib coverage pytest-cov`
(python 3.14), then run with `PYTHONPATH=/home/dev/workspaces/_refs/tmp/audit/covlib` set INSIDE the wrapper
(the wrapper unsets it: use `wrapper env PYTHONPATH=... .venv/bin/python -m pytest -p pytest_cov --cov=hermes.cron
--cov-branch --cov-report=term-missing ...`). Subprocesses the tests start (the real `hermes` binary) are not
covered unless you set up `coverage` subprocess measurement; say which you did. Report: branch coverage %,
statement %, the five least-covered modules with their %, and any branch that is unreachable on Linux (OS-only).

## (c) Pooled shuffled runs (standard 3)

Three runs of the package's tests in ONE pytest process each, in shuffled order with three different seeds. The
tree has no pytest-randomly; write a tiny plugin file under `/home/dev/workspaces/_refs/tmp/audit/measure/`
(`pytest_collection_modifyitems` shuffling `items` with `random.Random(seed)`, seed from an env var) and load it
with `-p` (add its folder to PYTHONPATH inside the wrapper). Report per run: seed, passed/failed/errors, failing ids
and whether each fails alone too (order dependence vs. plain failure). Leaks: before and after each run, count
`docker ps -a` containers (other agents run tests on this machine too: attribute only containers created during your
run whose names/labels your tests produce), child processes left (`ps -ef` under your user started after the run
began and still alive), files left in the repo (`git status --porcelain`, `find . -name '*.pyc' -newer <marker>`
outside `__pycache__` or corrupt), and files left in `/tmp` and in the test homes. Also run pytest with
`-W error::ResourceWarning -W error::pytest.PytestUnraisableExceptionWarning` once (or `-X dev`) and report unclosed
files/sockets/threads warnings, and list any `threading.enumerate()` threads alive at session end (a small
`pytest_sessionfinish` hook in the same plugin can print them).

Record the machine load (`uptime`) with every timing.

## Your final message

At most 40 lines: per package, the table for (a) with SHAs and RED/GREEN, the numbers for (b) and (c), the leaks
found with evidence, and anything you could not measure and why. Path of your notes file.

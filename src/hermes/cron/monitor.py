"""Monitor jobs: a cheap source watched for change, the model called only when it changed.

`main` 6dff2109aa: a job with `monitor_script` (a script under `scripts/`, run as any cron script)
or `monitor_url` (a page) runs the source first and hashes its exact output. Unchanged from the
last agent-triggering run: no model, nothing delivered. Changed, or the first run: the model gets a
diff and the new output after the prompt. A source that fails is an error, never a change, and the
stored hash is left alone. The hash and its time go to the job's `monitor_state`; the output to
`cron/output/<job>/monitor_last_output.txt` (for the next diff), both before the model runs, so a
failed run does not alert again on the same content.

A URL is fetched with `User-Agent: hermes-cron-monitor`, 30 s, up to 5 redirects with every hop
judged by the SSRF policy (`security.allow_private_urls`), the body cut at 256 KiB, decoded
leniently, neither stripped nor redacted (`main` f5dc0ddbf7, ac03ff92b3).
"""

import difflib
import enum
import hashlib
import logging
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.core.config.store import Config
from hermes.cron import script
from hermes.cron.record import Job, MonitorScript, MonitorUrl

log = logging.getLogger("hermes.cron")

MAX_DIFF = 4000
MAX_OUTPUT = 8000
URL_TIMEOUT = 30.0
MAX_URL_BYTES = 262_144
MAX_REDIRECTS = 5
SNAPSHOT = "monitor_last_output.txt"
BLOCKED = ("monitor_url blocked: private/internal or unsafe destination (intranet monitors need "
           "security.allow_private_urls: true)")


class Verdict(enum.StrEnum):
    FAILED = "failed"
    UNCHANGED = "unchanged"
    CHANGED = "changed"


@dataclass(frozen=True, slots=True)
class Watch:
    verdict: Verdict
    context: str = ""                      # CHANGED: the block the model reads after the prompt
    failure: script.Failed | None = None   # FAILED: why
    digest: str = ""                       # CHANGED: the new output's hash, to store
    output: str = ""


def digest(output: str) -> str:
    return hashlib.sha256(output.encode("utf-8", errors="replace")).hexdigest()


def diff(old: str, new: str) -> str:
    text = "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), fromfile="previous", tofile="current",
                                          lineterm=""))
    return text[:MAX_DIFF] + "\n... [diff truncated]" if len(text) > MAX_DIFF else text


def fetch(url: str, config: Config, environ: Mapping[str, str]) -> script.Result:
    """One bounded GET of a watched page."""
    from hermes.tools.net import Blocked, Http, HttpError, UrlPolicy

    if not url.lower().startswith(("http://", "https://")):
        return script.Failed(script.Why.BLOCKED, f"monitor_url must be http(s): {url!r}")
    http = Http(environ, UrlPolicy.from_settings(config, environ), timeout=URL_TIMEOUT,
                user_agent="hermes-cron-monitor")
    try:
        response = http.get(url, headers={"Accept-Encoding": "identity"}, max_bytes=MAX_URL_BYTES,
                            redirects=MAX_REDIRECTS, cut=True)
    except Blocked:
        return script.Failed(script.Why.BLOCKED, BLOCKED, BLOCKED)
    except HttpError as error:
        if error.status == 310:
            text = f"monitor_url exceeded {MAX_REDIRECTS} redirects"
            return script.Failed(script.Why.ERROR, text, text)
        if 300 <= error.status < 400:
            text = "monitor_url redirect without a Location header"
            return script.Failed(script.Why.ERROR, text, text)
        return script.Failed(script.Why.ERROR, f"monitor_url fetch failed: HTTP {error.status} {error.reason} for url "
                             f"{error.url!r}")
    except (OSError, ValueError) as error:
        return script.Failed(script.Why.ERROR, f"monitor_url fetch failed: {error}")
    return script.Ran(response.body.decode("utf-8", errors="replace"))


def _snapshot(folder: Path) -> str:
    try:
        path = folder / SNAPSHOT
        return path.read_text(encoding="utf-8-sig") if path.exists() else ""
    except (OSError, UnicodeDecodeError) as error:
        log.warning("Monitor: failed to read last output for %r: %s", folder.name, error)
        return ""


def watch(job: Job, folder: Path, runner: script.Runner, config: Config, environ: Mapping[str, str],
          last: str | None, cancel: threading.Event | None = None) -> Watch:
    """Run the source and compare with *last* (the stored hash; None on the first run). Writes the
    snapshot on a change; storing the new hash in the job is the caller's."""
    match job.monitor:
        case MonitorScript(name):
            got = runner.run(name, job.workdir, job.interpreter, cancel)
        case MonitorUrl(url):
            got = fetch(url, config, environ)
        case None:
            got = script.Failed(script.Why.ERROR, "monitor job has neither monitor_script nor monitor_url")
    if isinstance(got, script.Failed):
        return Watch(Verdict.FAILED, failure=got)
    new = digest(got.output)
    if last is not None and new == last:
        return Watch(Verdict.UNCHANGED)
    shown = got.output[:MAX_OUTPUT] + "\n... [output truncated]" if len(got.output) > MAX_OUTPUT else got.output
    current = f"### Current output\n\n```\n{shown}\n```"
    if last is None:
        context = ("## Monitor Baseline (first run)\n\nThis is the first observation of the monitored source — there "
                   "is no previous output to diff against.\n\n" + current)
    else:
        changes = diff(_snapshot(folder), got.output)
        context = ("## MONITOR CHANGE DETECTED\n\nThe monitored source's output changed since the last run.\n\n"
                   f"### Diff (previous → current)\n\n```diff\n{changes}\n```\n\n" + current)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / SNAPSHOT).write_text(got.output, encoding="utf-8")
    except OSError as error:
        log.warning("Monitor: failed to persist last output for %r: %s", job.id, error)
    return Watch(Verdict.CHANGED, context, digest=new, output=got.output)


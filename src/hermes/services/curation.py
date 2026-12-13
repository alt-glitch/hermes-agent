"""A profile's opt-in skill consolidation. Shared by the command, gateway timer and Desktop."""

import json
import os
import re
import stat
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from hermes import services
from hermes.agent import EndReason, Event, Session, SessionOptions, ToolFinished
from hermes.agent.review.curation import CuratorTask
from hermes.core import fs
from hermes.core.config.store import Config
from hermes.core.config.views import CuratorSection
from hermes.core.home import Home
from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.text import sanitize_display_text
from hermes.model import ModelError, RouteError
from hermes.plugins import notify_curator
from hermes.tools.knowledge.skills import ESSENTIAL_SKILLS, SkillSettings, curator, curator_backup, curator_library
from hermes.tools.knowledge.skills.hub_sources import contained
from hermes.tools.registry.types import SkillMerge

type Candidates = dict[str, Mapping[str, object]]


def _candidates(settings: SkillSettings) -> Candidates:
    return {row["name"]: row for row in curator_library.rows(settings, platform="curator")
            if row["provenance"] == "agent" and (curator_library.managed(row) or row.get("pinned"))
            and row["name"] not in ESSENTIAL_SKILLS and curator_library.safe_name(row["name"])}


def _prompt(rows: Candidates, protected: set[str], limit: int, *, preview: bool) -> str:
    """Use the original curator's two prompt strings and activity fields, including index_desc_limit."""
    texts = json.loads(resources.files(services).joinpath("curator_prompts.json").read_text(encoding="utf-8"))
    instructions = texts["curator_review_prompt"].replace("{desc_limit}", str(limit))
    if preview:
        instructions = texts["curator_dry_run_banner"] + "\n\n" + instructions
    parts = [instructions, "", f"Agent-created skills ({len(rows)}):", ""]
    for name, row in sorted(rows.items()):
        pin = "yes" if row.get("pinned") else "no"
        cron = "yes" if name in protected else "no"
        parts.append(f"- {name}  provenance=agent  state={row['state']}  pinned={pin}  cron={cron}  "
                     f"activity={row['activity_count']}  use={row['use_count']}  view={row['view_count']}  "
                     f"patches={row['patch_count']}  last_activity={row['last_activity_at'] or 'never'}")
    return "\n".join(parts)


def _literal(text: object) -> str:
    clean = " ".join(sanitize_display_text(str(text)).split())
    fence = "`" * (1 + max(map(len, re.findall(r"`+", clean)), default=0))
    return f"{fence} {clean} {fence}"


def _clip(text: str, length: int) -> str:
    return text[:length] + "…" if len(text) > length else text


@dataclass(slots=True)
class Review:
    model: str = ""
    provider: str = ""
    final: str = ""
    error: str | None = None
    calls: list[dict[str, str]] = field(default_factory=list)
    merges: list[SkillMerge] = field(default_factory=list)

    def observe(self, event: Event) -> None:
        if not isinstance(event, ToolFinished):
            return
        call = event.call
        self.calls.append({"name": call.name, "arguments": _clip(call.arguments, 400)})

    def run(self, home: Home, owner: ProfileOwner, env: Mapping[str, str], prompt: str, *, preview: bool) -> str:
        options = SessionOptions(source="curator", platform="curator", max_turns=9999, toolsets=("skills",),
                                 ignore_rules=True, background_review=False, detached_results=False,
                                 curator=CuratorTask(owner, preview))
        try:
            with Session.open(home, cwd=owner.path, environ=env, options=options) as session:
                self.model, self.provider = session.route.model, session.route.provider
                self.merges = session.tool_state.curator_merges
                turn = session.run_turn(prompt, self.observe)
                self.final = turn.text.strip()
                if turn.reason is not EndReason.ANSWER:
                    self.error = f"Review stopped ({turn.reason.value})."
        except (OSError, ValueError, ModelError, RouteError) as error:
            # Provider diagnostics may contain secrets. Leave a useful class of error in the report.
            self.error = f"Review failed ({type(error).__name__}). Check the curator model and profile settings."
        owner.check()
        return self.error or _clip(self.final, 240) or "no change"


def _save(owner: ProfileOwner, started: datetime, data: Mapping[str, object],
          text: str) -> tuple[Path, Callable[[], None]]:
    owner.check()
    root = contained(owner.path, "logs/curator")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = started.strftime("%Y%m%d-%H%M%S")
    folder = root / stamp
    suffix = 1
    while True:
        try:
            folder.mkdir(mode=0o700)
            break
        except FileExistsError:
            suffix += 1
            folder = root / f"{stamp}-{suffix}"
    identity = folder.lstat()
    written: dict[Path, os.stat_result] = {}

    def check() -> None:
        owner.check()
        current = contained(owner.path, f"logs/curator/{folder.name}")
        if not os.path.samestat(identity, current.lstat()):
            raise ValueError("The report directory changed.")
        for path, previous in written.items():
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not os.path.samestat(info, previous)
                    or info.st_size != previous.st_size or info.st_ctime_ns != previous.st_ctime_ns
                    or info.st_mtime_ns != previous.st_mtime_ns):
                raise ValueError("The report changed.")

    files = {"run.json": json.dumps(data, ensure_ascii=False, indent=2) + "\n", "REPORT.md": text}
    receipt = data["cron_rewrites"]
    if isinstance(receipt, dict) and receipt["jobs_updated"]:
        files["cron_rewrites.json"] = json.dumps(receipt, ensure_ascii=False, indent=2) + "\n"
    for filename, body in files.items():
        check()
        path, payload = folder / filename, body.encode()
        fs.atomic_write(path, payload, mode=0o600, create_only=True, before_replace=check)
        written[path] = path.lstat()
        check()
        if written[path].st_size != len(payload) or fs.read_regular_bytes(path, follow_symlinks=False) != payload:
            raise ValueError("The report contents changed during publication.")
    check()
    return folder, check


def _finish(home: Home, owner: ProfileOwner, started: datetime, elapsed: float, automatic: curator.Transitions,
            review: Review, before: Candidates, after: Candidates, message: str, *, preview: bool,
            consolidate: bool, notify: bool) -> str:
    added, removed = sorted(after.keys() - before.keys()), sorted(before.keys() - after.keys())
    transitions = [{"name": name, "from": before[name]["state"], "to": after[name]["state"]}
                   for name in sorted(before.keys() & after.keys()) if before[name]["state"] != after[name]["state"]]
    recorded = {m.source: m.target for m in review.merges}
    merged = [{"name": name, "into": recorded[name]} for name in removed if name in recorded]
    pruned = [{"name": name} for name in removed if name not in recorded]
    rewrites = [row for merge in review.merges for row in merge.rewrites]
    updated = len({row["job_id"] for row in rewrites})
    scanned = max((merge.scanned for merge in review.merges), default=0)
    counts = {"before": len(before), "after": len(after), "delta": len(after) - len(before),
              "archived_this_run": len(removed), "added_this_run": len(added), "consolidated_this_run": len(merged),
              "pruned_this_run": len(pruned), "state_transitions": len(transitions), "cron_jobs_rewritten": updated,
              "tool_calls_total": len(review.calls)}
    auto = dict(automatic.counts)
    auto["marked_stale"] = auto.pop("stale")
    if preview:
        auto = {name: value if name == "checked" else 0 for name, value in auto.items()}
    data = {"started_at": started.isoformat(), "duration_seconds": round(elapsed, 2),
            "model": review.model, "provider": review.provider, "auto_transitions": auto,
            "counts": counts, "tool_call_counts": Counter(call["name"] for call in review.calls),
            "tool_calls": review.calls, "llm_final": review.final, "llm_summary": message, "llm_error": review.error,
            "archived": removed, "added": added, "consolidated": merged, "pruned": pruned,
            "pruned_names": [item["name"] for item in pruned], "state_transitions": transitions,
            "cron_rewrites": {"rewrites": rewrites, "jobs_updated": updated, "jobs_scanned": scanned}}
    summary = f"{automatic.summary}; llm: {message}"
    if merged:
        summary += "\n" + "\n".join(f"{item['name']} → {item['into']}" for item in merged)
    title = "Curator preview" if preview else "Curator review"
    text = (f"# {title}\n\n{started.isoformat()}\n\n{summary}\n\n"
            f"## Skills\n\n{len(before)} before, {len(after)} after.\n\n"
            f"## Model report\n\n{review.final or message}\n")
    if rewrites:
        text += "\n## Scheduled jobs updated\n"
        for row in rewrites:
            prior, current = (_literal(", ".join(names)) for names in (row["before"], row["after"]))
            text += f"\n- {_literal(row['job_name'])} ({_literal(row['job_id'])}) — {prior} → {current}"
        text += "\n"
    summary = sanitize_display_text(summary)
    try:
        folder, check = _save(owner, started, data, text)
    except (OSError, ValueError):
        owner.check()
        return f"{summary}. Curator report unavailable."
    if not preview or consolidate:
        curator.reviewed(owner, ("dry-run auto: " if preview else "auto: ") + summary, elapsed, folder)
    if notify:
        notify_curator(home, owner, folder, preview, check)
    return summary


def run(home: Home, owner: ProfileOwner, env: Mapping[str, str], config: Config, protected: set[str], *,
        automatic: bool, preview: bool, consolidate: bool) -> str:
    options = config.view(CuratorSection)
    if not options.enabled:
        raise ValueError("The skill curator is disabled.")
    started, clock = datetime.now(UTC), time.monotonic()
    owner.check()
    if consolidate and not preview and options.backup.enabled:
        curator_backup.snapshot(owner, options.backup, "pre-curator-run")
    result = curator.review(home, config, env, protected, owner=owner, scheduled=automatic, preview=preview)
    if result is None:
        return ""
    owner.check()
    settings = SkillSettings.parse(home, config, env)
    before = _candidates(settings)
    review = Review()
    summary = "skipped (no candidates)" if consolidate else "skipped (consolidation off)"
    if consolidate and before:
        prompt = _prompt(before, protected, settings.desc_limit, preview=preview)
        summary = review.run(home, owner, env, prompt, preview=preview)
    owner.check()
    after = _candidates(settings) if consolidate and before else before
    return _finish(home, owner, started, time.monotonic() - clock, result, review, before, after, summary,
                   preview=preview, consolidate=consolidate, notify=env.get("HERMES_IGNORE_USER_CONFIG") != "1")

"""Inspect the decision a terminal request would receive, without entering the prompt or execution loop."""

import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

from hermes.cli.commands.config.effective import secrets
from hermes.cli.context import Context
from hermes.cli.table.approvals import Suggest, Test
from hermes.core.clock import Instant
from hermes.core.config.store import Config, ConfigStore, Unreadable
from hermes.core.units import epoch_seconds
from hermes.store import approval_history
from hermes.tools.approval import Allow, Ask, Assessment, Policy, assess, detect, grants, suggest, visible
from hermes.tools.exec.policy import isolated


def usage(ctx: Context) -> int:
    print("""usage: hermes approvals <subcommand>

subcommands:
  suggest    Mine past approval decisions into a proposed
             command_allowlist (dry by default; --apply N,M to merge)
  test       Dry-run the approval verdict for a command without
             executing it (exit 0 allow / 2 ask / 3 deny)

Run `hermes approvals <subcommand> -h` for details.""")
    return 1


class Verdict(NamedTuple):
    verdict: str
    exit_code: int
    rule: str | None
    detail: str


def _verdict(result: Assessment, backend: str, sandbox: bool) -> Verdict:
    decision, source, rule = result
    if isinstance(decision, Allow):
        if source == "isolated":
            why = (f"env_type '{backend}' is an isolated container backend; "
                   "the runtime skips all command guards for it except approvals.deny")
        elif source == "bypass":
            why = "approval bypass active (--yolo or approvals.mode: off); only hardline/deny rules would block"
        elif source in ("allowlist", "granted"):
            why = "matches command_allowlist in config.yaml (permanently approved)"
        else:
            why = "no guard matched; would run without a prompt"
        return Verdict("allow", 0, None, why)
    if isinstance(decision, Ask):
        if decision.one_shot:
            why = ("the hardline scan could not read the whole command: the runtime asks a human "
                   "once (no session/always scope; smart approval does not decide it) and refuses it "
                   "where no human can answer (cron, -q, unattended platforms)")
        else:
            why = ("matches a dangerous-command pattern; the runtime would raise an interactive "
                   f"approval prompt (pattern key: {decision.keys[0]!r})")
        return Verdict("ask-approval", 2, rule, why)
    if source in ("deny", "unreadable"):
        even = "even in an isolated container, under" if sandbox else "even under"
        if source == "unreadable":
            why = ("the approvals.deny rules could not be read (config.yaml is unreadable, has a formatting error, "
                   f"or its approvals section is malformed): every command is blocked {even} --yolo / mode=off "
                   "until it is fixed (`hermes config check`)")
        else:
            why = f"matches a user-defined approvals.deny rule in config.yaml (blocked {even} --yolo / mode=off)"
        return Verdict("user-deny", 3, rule, why)
    if source == "incomplete":
        return Verdict("scan-incomplete-deny", 3, rule,
                       "the hardline scan could not read the whole command, so only a human may approve "
                       "it; --yolo / approvals.mode: off (like cron/-q/unattended contexts) refuse it")
    if source == "sudo":
        return Verdict("hardline-deny", 3, rule, "sudo stdin guard (unconditional block)")
    return Verdict("hardline-deny", 3, rule,
                   "matches the hardline blocklist (never bypassable, blocked even under --yolo / approvals.mode=off)")


def preview(ctx: Context[Test]) -> int:
    words = ctx.args.command_words
    if words[:1] == ["--"]:
        words = words[1:]
    if not words:
        print("usage: hermes approvals test [--env-type TYPE] [--json] -- <command...>")
        return 1
    command = " ".join(words)
    backend = ctx.args.env_type or "local"
    try:
        env = secrets(ctx)
        config = ConfigStore(ctx.home.path).load(lookup=env.get)
    except (Unreadable, OSError, UnicodeError):
        env = dict(ctx.environ)
        config = Config({})
        readable = False
    else:
        readable = True
    policy = Policy.read(config, env, platform="cli", oneshot=False, human=True,
                         hermes_home=str(ctx.home.path), cwd=str(Path.cwd()))
    if not readable:
        policy = replace(policy, deny_readable=False)
    sandbox = isolated(config, env, backend=backend)
    result = assess(command, policy, frozenset(), isolated=sandbox)
    verdict = _verdict(result, backend, sandbox)
    variants = list(dict.fromkeys((command, *detect.commands(command, context=policy.context))))
    if ctx.args.json:
        print(json.dumps({"command": command, "env_type": backend, **verdict._asdict(),
                          "normalized_variants": variants}, indent=2))
    else:
        print(f"command : {visible(command)}")
        print(f"env-type: {visible(backend)}")
        print(f"verdict : {verdict.verdict}  (exit {verdict.exit_code})")
        if verdict.rule:
            print(f"rule    : {visible(verdict.rule)}")
        print(f"detail  : {visible(verdict.detail)}")
        print("normalized trace (variants the detectors evaluated):")
        for variant in variants:
            print(f"  - {visible(variant)}")
    return verdict.exit_code


def _selection(raw: str, proposals: list[suggest.Proposal]) -> list[str]:
    selected: list[str] = []
    for part in raw.split(","):
        if not (value := part.strip()):
            continue
        try:
            index = int(value)
        except ValueError:
            raise ValueError(f"invalid selection {value!r} — expected numbers like 1,3") from None
        if not 1 <= index <= len(proposals):
            raise ValueError(f"selection {index} out of range (1..{len(proposals)})")
        pattern = proposals[index - 1].pattern
        if pattern not in selected:
            selected.append(pattern)
    if not selected:
        raise ValueError("no valid selections in --apply")
    return selected


def _show(proposals: list[suggest.Proposal], days: int) -> None:
    window = "all history" if days <= 0 else f"last {days} days"
    if not proposals:
        print(f"No allowlist candidates found in approval history ({window}).\n"
              "Either nothing dangerous was approved often enough "
              "(see --min-count/--days), or the approved classes are excluded for safety.")
        return
    print(f"Proposed command_allowlist additions (from approval history, {window}):\n")
    for index, proposal in enumerate(proposals, 1):
        print(f"  {index}. {proposal.pattern}    — approved {proposal.count}x")
        print(f"       class: {suggest.CLASS}")
        for example in proposal.examples:
            print(f"       e.g. {visible(example)}")
    print("\nNothing has been changed. Apply selected entries with:\n"
          "  hermes approvals suggest --apply 1,3\n"
          "Entries are merged into command_allowlist in ~/.hermes/config.yaml.")


def recommend(ctx: Context[Suggest]) -> int:
    args = ctx.args
    path = Path(args.db) if args.db else ctx.home.path / "state.db"
    if not path.is_file():
        print(f"Session database not found: {path}")
        return 1
    try:
        env = secrets(ctx)
        config = ConfigStore(ctx.home.path).load(lookup=env.get)
        policy = Policy.read(config, env, platform="cli", oneshot=False, human=True,
                             hermes_home=str(ctx.home.path), cwd=str(Path.cwd()))
        now = Instant.now().epoch_seconds
        cutoff = epoch_seconds(now - args.days * 86400 if 0 < args.days <= now / 86400 else 0)
        history = approval_history.read(path, cutoff)
    except (sqlite3.Error, Unreadable, OSError, UnicodeError) as error:
        print(f"Cannot read approval history: {error}")
        return 1
    proposals = suggest.proposals(history, policy, min_count=args.min_count, limit=args.limit)
    if args.apply_indices is not None:
        try:
            applied = _selection(args.apply_indices, proposals)
            merged = grants.merge(ctx.home.path, applied)
        except (ValueError, OSError, Unreadable) as error:
            print(f"--apply error: {error}")
            return 1
        if args.json:
            print(json.dumps({"applied": applied, "allowlist_size": len(merged)}))
        else:
            print("Added to command_allowlist:")
            for pattern in applied:
                print(f"  + {pattern}")
            print(f"\ncommand_allowlist now has {len(merged)} entries (~/.hermes/config.yaml).")
    elif args.json:
        rows = [{"n": index, "pattern": p.pattern, "kind": "glob", "count": p.count,
                 "classes": [suggest.CLASS], "examples": p.examples} for index, p in enumerate(proposals, 1)]
        print(json.dumps({"db": str(path), "days": args.days, "proposals": rows}, indent=2))
    else:
        _show(proposals, args.days)
    return 0

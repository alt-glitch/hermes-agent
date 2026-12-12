"""Inspect shell hook consent and test the same protocol used in agent turns."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.commands.config import effective
from hermes.core.config.views import ConfigRoot
from hermes.tools import shell_hooks as hooks

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.hooks import Revoke, Test


def usage(ctx: Context) -> int:
    print("Usage: hermes hooks {list|test|revoke|doctor}")
    print("Run 'hermes hooks --help' for details.")
    return 0


@dataclass(frozen=True, slots=True)
class Inspection:
    runner: hooks.Runner
    scripts: tuple[hooks.Script, ...]
    approvals: dict[tuple[str, str], hooks.Approval]
    config: ConfigRoot

    @classmethod
    def at(cls, ctx: Context[object]) -> Inspection:
        env = effective.secrets(ctx)
        config = effective.config(ctx, "hermes hooks", env).view(ConfigRoot)
        return cls(hooks.Runner(ctx.home, Path.cwd(), env), hooks.configured(config.hooks),
                   hooks.Consent(ctx.home).entries(), config)


def _filter(matcher: str) -> str:
    return f" matcher={matcher!r}" if matcher else ""


def listing(ctx: Context) -> int:
    state = Inspection.at(ctx)
    outbound = hooks.outbound(state.config.hooks, state.runner.env)
    if not state.scripts and not outbound:
        print("No shell hooks or outbound webhooks configured in ~/.hermes/config.yaml.")
        print("See `hermes hooks --help` or")
        print("    apps/docs/content/en/user-guide/features/hooks.md")
        print("for the config schema and worked examples.")
        return 0
    if state.scripts:
        print(f"Configured shell hooks ({len(state.scripts)} total):\n")
        grouped: dict[str, list[hooks.Script]] = {}
        for item in state.scripts:
            grouped.setdefault(item.event, []).append(item)
        for event, scripts in sorted(grouped.items()):
            print(f"  [{event}]")
            for script in scripts:
                approved = state.approvals.get(script.key)
                status = "✓ allowed" if approved else "✗ not allowlisted"
                print(f"    - {script.command}{_filter(script.matcher)} (timeout={script.timeout}s, {status})")
                if approved and approved.when:
                    print(f"      approved_at: {approved.when}")
                    current = script.mtime(state.runner.cwd)
                    if current and approved.mtime and current > approved.mtime:
                        print(f"      ⚠ script modified since approval (was {approved.mtime}, now {current}) — "
                              "run `hermes hooks doctor` to re-validate")
            print()
    else:
        print("No shell hooks configured in ~/.hermes/config.yaml.")
    if outbound:
        print(f"Configured outbound webhooks ({len(outbound)} total):\n")
        for target in outbound:
            print(f"  - {target.label}")
            print(f"      url:     {target.url}")
            events = ", ".join(target.events)
            print(f"      events:  {events}{_filter(target.matcher)} (timeout={target.timeout}s, "
                  f"{'signed' if target.signed else 'UNSIGNED'})")
        print()
    return 0


def revoke(ctx: Context[Revoke]) -> int:
    command = ctx.args.command
    try:
        removed = hooks.Consent(ctx.home).revoke(command)
    except (OSError, ValueError) as error:
        print(f"Could not update hook approvals: {error}")
        return 1
    if not removed:
        print(f"No allowlist entry found for command: {command}")
        return 0
    print(f"Removed {removed} allowlist entry/entries for: {command}")
    print("Note: a running gateway stops running it within about 30 seconds (unless "
          "--accept-hooks / HERMES_ACCEPT_HOOKS / hooks_auto_accept approves every hook there); "
          "other running processes keep it until they restart.")
    return 0


def _sample(event: str, *, check: bool = False) -> dict[str, object]:
    session = {"session_id": "test-session"}
    task = {**session, "task_id": "test-task"}
    turn = {**task, "turn_id": "test-turn"}
    chat = {**session, "model": "gpt-4", "platform": "cli"}
    if event in {"pre_tool_call", "on_tool_start", "post_tool_call"}:
        tool: dict[str, object] = dict(tool_name="terminal", args={"command": "echo hello"}, **task,
                                      tool_call_id="test-call")
        if event == "post_tool_call":
            tool.update(result='{"output": "hello"}', duration_ms=42)
        return tool
    if event in {"pre_api_request", "post_api_request", "pre_auxiliary_call", "post_auxiliary_call"}:
        aux = event.endswith("auxiliary_call")
        model = "claude-haiku-4-5" if aux else "claude-sonnet-4-6"
        api: dict[str, object] = dict(platform="cli", model=model, provider="anthropic", base_url="https://api.anthropic.com",
                   api_mode="anthropic_messages", api_call_count=1)
        if aux:
            api = dict(aux_task="title_generation", **turn, api_request_id="aux-0123abcd", **api,
                       retry_count=0, streaming=False)
        else:
            api = {**task, **api}
        if event.startswith("pre_"):
            return dict(**api, message_count=2 if aux else 4, tool_count=0 if aux else 12,
                        approx_input_tokens=256 if aux else 2048, request_char_count=1024 if aux else 8192,
                        max_tokens=64 if aux else 4096)
        api.update(api_duration=0.42 if aux else 1.234, started_at=1756000000.0)
        if aux:
            return dict(**api, ended_at=1756000000.42, finish_reason="stop", response_model=model,
                        usage={"input_tokens": 256, "output_tokens": 12}, assistant_content_chars=40,
                        assistant_tool_call_count=0, error=None, error_type=None)
        return dict(**api, ended_at=1756000001.234, first_chunk_at=1756000000.512, finish_reason="stop",
                    message_count=4, response_model=model, usage={"input_tokens": 2048, "output_tokens": 512},
                    context_length=200000, assistant_content_chars=1200, assistant_tool_call_count=0,
                    moa_references=None)
    curator = "/home/user/.hermes/logs/curator/20260101-000000"
    samples: dict[str, dict[str, object]] = {
        "pre_llm_call": dict(**session, user_message="What is the weather?", conversation_history=[],
                             is_first_turn=True, model="gpt-4", platform="cli"),
        "post_llm_call": chat,
        "pre_verify": dict(**chat, coding=True, attempt=0, final_response="All done — the change is applied.",
                           changed_paths=["src/app.tsx"]),
        "on_session_start": session,
        "on_session_open": dict(**session, platform="cli", reason="create"),
        "on_session_end": dict(**turn, completed=True, failed=False, interrupted=False,
                               turn_exit_reason="text_response(stop)", model="gpt-4", platform="cli"),
        "on_session_finalize": session, "on_session_reset": session,
        "on_session_delete": dict(**session, reason="delete", profile="default"),
        "post_curator_run": dict(run_dir=curator, run_json_path=f"{curator}/run.json",
                                 report_md_path=f"{curator}/REPORT.md", dry_run=False),
        "subagent_stop": dict(parent_session_id="parent-sess", child_role=None, child_status="completed",
                              child_summary="Synthetic summary for hooks test", duration_ms=1234,
                              tool_call_history=[dict(tool_name="write_file", input_bytes=128, output_bytes=32,
                                                      status="ok", tool_input={"argument_keys": ["content", "path"],
                                                                          "targets": {"path": "notes/report.txt"}})]),
    }
    return samples.get(event, {"extra": {}} if check else session)


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 3] + "..."


def test(ctx: Context[Test]) -> int:
    args = ctx.args
    if args.event not in hooks.EVENTS:
        print(f"Unknown event: {args.event!r}")
        print(f"Valid events: {', '.join(sorted(hooks.EVENTS))}")
        return 0
    payload = _sample(args.event)
    if args.for_tool:
        payload["tool_name"] = args.for_tool
    if args.payload_file:
        try:
            custom = json.loads(Path(args.payload_file).read_text(encoding="utf-8-sig"))
        except (ValueError, OSError) as error:
            print(f"Error reading payload file: {error}")
            return 0
        if isinstance(custom, dict):
            payload.update(custom)
        else:
            print(f"Warning: {args.payload_file} is not a JSON object; ignoring")
    state = Inspection.at(ctx)
    selected = [s for s in state.scripts if s.event == args.event and (not args.for_tool or s.matches(args.for_tool))]
    if not selected:
        print(f"No shell hooks configured for event: {args.event}")
        if args.for_tool:
            print(f"(with matcher filter --for-tool={args.for_tool})")
        return 0
    print(f"Firing {len(selected)} hook(s) for event '{args.event}':\n")
    for script in selected:
        print(f"  → {script.command}")
        result = state.runner.run(script, payload)
        if result.status == "error":
            print(f"      ✗ error: {result.err}")
        elif result.status == "timeout":
            print(f"      ✗ timed out after {result.elapsed}s")
        else:
            print(f"      exit={result.code}  elapsed={result.elapsed}s")
            for stream, value in (("stdout", result.out), ("stderr", result.err)):
                if value.strip():
                    print(f"      {stream}: {_short(value.strip(), 400)}")
        if answer := result.decision(script):
            print(f"      parsed (Hermes wire shape): {json.dumps(hooks.wire(answer))}")
        else:
            print("      parsed: <none — hook contributed nothing to the dispatcher>")
        print()
    return 0


def doctor(ctx: Context) -> int:
    state = Inspection.at(ctx)
    if not state.scripts:
        print("No shell hooks configured — nothing to check.")
        return 0
    print(f"Checking {len(state.scripts)} configured shell hook(s)...\n")
    issues = 0
    for script in state.scripts:
        print(f"  [{script.event}] {script.command}")
        issues += _diagnose(script, state)
        print()
    if issues:
        print(f"{issues} issue(s) found.  Fix before relying on these hooks.")
    else:
        print("All shell hooks look healthy.")
    return 0


def _diagnose(script: hooks.Script, state: Inspection) -> int:
    executable = script.executable(state.runner.cwd)
    if executable:
        print("      ✓ script exists and is executable")
    else:
        print("      ✗ script missing or not executable (chmod +x the file, or fix the path)")
    approved = state.approvals.get(script.key)
    if approved is None:
        print("      ✗ not allowlisted — hook will NOT fire at runtime "
              "(run with --accept-hooks once, or confirm at the TTY prompt)")
        print("      \u2139 skipped JSON smoke test — not allowlisted yet. "
              "Approve the hook first (via TTY prompt or --accept-hooks), then re-run `hermes hooks doctor`.")
        return int(not executable) + 1
    print(f"      ✓ allowlisted (approved {approved.when or '?'})")
    issues = int(not executable)
    now = script.mtime(state.runner.cwd)
    if now and approved.mtime:
        if now > approved.mtime:
            issues += 1
            print(f"      ⚠ script modified since approval (was {approved.mtime}, now {now}) — review changes, "
                  "then `hermes hooks revoke` + re-approve to refresh")
        elif now == approved.mtime:
            print("      ✓ script unchanged since approval")
    if not executable:
        return issues
    result = state.runner.run(script, _sample(script.event, check=True))
    if result.status == "error":
        print(f"      ✗ execution error: {result.err}")
        return issues + 1
    if result.status == "timeout":
        print(f"      ✗ timed out after {result.elapsed}s on synthetic payload (timeout={script.timeout}s)")
        return issues + 1
    duration = f"exit={result.code}, {result.elapsed}s"
    if not result.out.strip():
        print(f"      ✓ ran clean with empty stdout ({duration}) — hook is observer-only")
    else:
        try:
            json.loads(result.out)
        except ValueError:
            print(f"      ✗ stdout was not valid JSON ({duration}): {_short(result.out.strip(), 120)}")
            return issues + 1
        print(f"      ✓ produced valid JSON on synthetic payload ({duration})")
    return issues


def prompt(ctx: Context) -> bool:
    """The local terminal owns first-use prompts. The runtime never reads a host's stdin."""
    import sys

    from hermes.tools.approval import visible

    if ctx.ignores_user_config or not sys.stdin.isatty() or not sys.stdout.isatty():
        return True

    def confirm(script: hooks.Script) -> bool:
        print("\n⚠ Hermes is about to register a shell hook that will run a\n  command on your behalf.\n")
        print(f"    Event:   {script.event}\n    Command: {visible(script.command)}\n")
        print("  Commands run with your full user credentials.  Only approve\n  commands you trust.")
        try:
            return input("Allow this hook to run? [y/N]: ").strip().lower() in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            print()
            return False

    try:
        env = effective.secrets(ctx)
        config = effective.config(ctx, "hermes hooks", env)
        hooks.activate(ctx.home, config, env, Path.cwd(), accept=bool(getattr(ctx.args, "accept_hooks", False)),
                       confirm=confirm)
    except (OSError, ValueError) as error:
        print(f"Could not record hook approval: {error}", file=sys.stderr)
        return False
    return True

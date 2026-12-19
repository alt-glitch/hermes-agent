"""Every config.yaml key: its default, its kind, whether it is a secret, and what it does.

This table is the one source for the defaults, `config set` typing, secret routing and the
key docs. A plain dict is a section; `F(default, doc)` is a leaf whose kind is inferred from
the default unless given. Keys the runtime reads without a seeded default are in `UNSEEDED`.
"""

from hermes.core.config.schema import F, Kind

TABLE = {
    "model": F("", kind=Kind.TEXT),
    "providers": F({}),
    "fallback_providers": F([]),
    # min_switch_reset_seconds: opt-in (0 = off). When a rate-limited primary declares a reset
    # sooner than this many seconds, stay on it (the retry backoff rides out the window) instead
    # of switching the turn to a fallback model.
    "fallback": {
        "min_switch_reset_seconds": F(0),
    },
    "credential_pool_strategies": F({}),
    "toolsets": F(["hermes-cli"]),
    # journal_mode: SQLite journal mode for every Hermes DB. "wal" default; use "delete" on
    # weak-fsync/shared filesystems where WAL is not crash-safe (macOS virtiofs, NFS, SMB).
    "database": {
        "journal_mode": F("wal"),
        "wal_autocheckpoint": F(None, "WAL sizing pragmas (ints). None = SQLite defaults (autocheckpoint 1000 pages, no limit).", kind=Kind.INT),
        "journal_size_limit": F(None, kind=Kind.INT),
    },
    # Server-process fd soft limit (clamped to the hard limit) + glibc arena cap; 0/false/null =
    # off.
    "runtime": {
        "nofile_soft_limit": F(4096, nullable=True),
        "malloc_arena_max": F(4, nullable=True),
    },
    "max_concurrent_sessions": F(None, "Global active chat session cap across CLI, TUI/dashboard, and messaging. None/0 = unbounded.", kind=Kind.INT),
    "max_live_sessions": F(16, "Soft LRU cap on in-memory TUI/desktop/dashboard sessions. Above it the gateway evicts the least-recently-active DETACHED sessions (no live client); reopening re-resumes from disk. 0/null disables.", nullable=True),
    "session": {
        "terminal_continue": F(True, "Per-terminal `hermes -c`: each CLI session writes a breadcrumb under $HERMES_HOME/terminal-sessions/<terminal-id>, so bare -c/--continue resumes THIS terminal's session (tmux/kitty/wezterm pane, tty). false = resume globally most-recent."),
    },
    # Where the TUI/desktop gateway stages session file attachments (uploads, pasted text).
    # "hermes-home" (default) keeps <profile home>/attachments — the dir container backends
    # bind-mount, so @file: refs resolve in the sandbox. "workspace" opts into <session
    # workspace>/.hermes/attachments: staging lands inside the allowed ref root, so the same
    # profile's agent can always read its own attachments back. Read per profile from that
    # profile's config; a remote (ssh) workspace keeps the profile home dir either way.
    "attachments": {
        "storage": F("hermes-home"),
    },
    "agent": {
        "max_turns": F(None, "Turn cap. null = unlimited (default; caps caused silent mid-task truncation). Positive int caps; \"none\"/\"unlimited\"/\"inf\"/0/-1 also mean unlimited (resolve_turn_limit)."),
        "budget_warning_ratio": F(None, "Optional one-time model-visible checkpoint warning before a finite turn cap is exhausted. null = off; set a ratio strictly between 0 and 1 (for example, 0.75).", kind=Kind.FLOAT),
        "run_budget_seconds": F(None, "Wall-clock budget (seconds) per run. null = off. When set: one-time wrap-up notice at 80% elapsed; implicit provider stale timeouts capped to remaining budget. CLI equivalent: `hermes chat --run-budget N`.", kind=Kind.FLOAT),
        "gateway_timeout": F(1800, "Gateway inactivity timeout (seconds). Only fires when the agent is completely idle — not while calling tools or receiving API responses. 0 = unlimited."),
        "gateway_turn_lease_timeout": F(5, "Max seconds an alias routing key waits for the active turn holding the same session lease; on expiry the message is rejected with a resend notice. Keep short: Telegram dispatches sequentially, so a waiter delays unrelated topics. Non-positive -> 5s."),
        # Per-session AIAgent cache in the gateway. Each entry keeps a warm prompt prefix AND
        # the full transcript: too small re-pays uncached prompts, too large fills the heap.
        "agent_cache": {
            "max_size": F(128, "LRU entry cap"),
            "idle_ttl_secs": F(3600, "evict agents idle this long"),
            "memory_high_mb": F("auto", "Anonymous-RSS budget (MB) above which LRU transcripts are shed (reloaded from disk next turn). \"auto\" = derive from cgroup memory limit (or total RAM); number = explicit; 0/off = disable the pass."),
            "max_evictions_per_pass": F(16, "Max sessions shed per pass (teardown bursts can't stall the gateway) and the number of most-recently-used sessions the pass never touches."),
            "protect_recent": F(8),
        },
        "restart_drain_timeout": F(0, "Force-interrupt budget (seconds) once gateway stop()/drain has begun (SIGTERM, and the final phase of in-band restart). 0 = interrupt immediately. Keep under systemd TimeoutStopSec or risk SIGKILL mid-cleanup; for /restart prefer restart_after_turn_timeout so turns finish BEFORE stop()."),
        "cron_drain_timeout": F(30, "Floor under the stop()/drain wait (seconds) for cron jobs and api_server runs. Interrupted chat turns resume on the next message, but an interrupted cron run is recorded as a permanent failure and an interrupted /v1 run fails its waiting caller, so neither may inherit restart_drain_timeout's 0. Clamped to the shutdown-watchdog leash minus teardown headroom (~50s unless TimeoutStopSec is raised). 0 = opt out."),
        "restart_after_turn_timeout": F(1800, "In-band restart (/restart, SIGUSR1, `hermes update`) is \"restart when idle\": the gateway keeps serving (new turns, notices, delegation completions) and restarts at the first moment no work is in flight. Live work is never interrupted on a timer: each time this many seconds pass with work still running, a WARNING names every unit and the wait continues. Only a forced restart (`pause-for-update` with force) or SIGTERM stops live work."),
        "build_wait_timeout": F(600, "Max seconds a submitted prompt waits for the deferred agent build (MCP discovery, model metadata, skills scan) before failing visibly. The prompt is delivered as soon as the build completes (progress notice past 30s), so this only fires on a hung build. Raise for many slow/unreachable MCP servers."),
        "api_max_retries": F(3, "Hermes-level retries for API errors (connection drops, timeouts, 5xx) around the whole call; the SDK also retries (max_retries=2). Set 1 for fast failover to fallbacks; raise for longer hiccups."),
        "codex_request_compression": F(True, "zstd to official Codex; a bare-400 frame resends as JSON"),
        "auto_recovery_cycles": F(5, "Once api_max_retries AND the fallback chain are spent on a transient outage (5xx, overloaded/529, connect/read timeouts) with nothing delivered yet, wait and retry this many more cycles (jittered 15/30/60/60/60s; a provider Retry-After wins up to 120s) with a visible \"retrying automatically\" countdown instead of ending the turn. Esc/interrupt stops the wait; auth/format/billing/policy errors never enter. 0 disables."),
        "stream_drain_timeout": F(2.0, "Seconds the Codex/Responses stream may keep reading after its terminal frame so the relay finalizer can run. Relays that never close the SSE socket after response.completed would otherwise wedge the turn until the idle watchdog discards the already-billed response. 0 skips the drain. Well-behaved endpoints close immediately and never wait this long."),
        # Empty-response retry guard. Empty retries re-send the full input at full price; this
        # stops re-billing deterministic empties (unsignaled refusals, zero output tokens) while
        # failing open on ambiguous evidence (missing usage, any tokens, model/provider change).
        "empty_response_guard": {
            "enabled": F(True, "False = legacy fixed 3 retries unconditionally"),
            "cost_threshold_usd": F(0.25, "When one empty attempt's estimated input cost >= this USD, the streak's retry budget drops from 3 to 1. Unknown pricing / missing usage leaves it untouched."),
        },
        "service_tier": F("", "Fast mode: \"\" / \"normal\" (off), \"fast\" (always), \"auto\" (first fast_auto_seconds of every turn), \"cold\" (first turn of a session only)."),
        "fast_auto_seconds": F(60),
        "text_verbosity": F("", "Responses-only `text.verbosity` (never chat_completions): \"\" = not sent, or low | medium | high."),
        "daybreak": F(False, "opt-in; only catalog-listed Codex models (agent/codex_service_tiers.py)"),
        "tool_use_enforcement": F("auto", "System-prompt guidance telling the model to call tools instead of describing actions. \"auto\" = gpt/codex models; true/false = force for all models; or a list of model-name substrings (e.g. [\"gpt\", \"codex\", \"gemini\", \"qwen\"])."),
        "execution_guidance": F("auto", "Execution-discipline prompt block (tool persistence, tools for arithmetic/system facts, read-back after external writes, count reconciliation, literal identifiers, verification-gated completion). Chosen once per session by model name (byte-stable). \"auto\" = gpt/codex/grok/deepseek/kimi/qwen/glm/minimax/mimo/mistral; true/false = force; or a list of model-name substrings."),
        "intent_ack_continuation": F("auto", "When the model narrates an action (\"I'll go check the logs...\") but emits no tool call, inject a \"continue now, execute the tools\" nudge and loop (max 2 nudges/turn). Corrective sibling of tool_use_enforcement. \"auto\" = codex_responses api_mode only; true = all api_modes (fixes Gemini/Claude \"stops after stating intent\"); false = never; or a list of model-name substrings."),
        "stall_guards": F(True, "Anti-stall guards: (1) identical-call loop breaker appends a notice when the same tool is called 3+ times with identical args AND results (never blocks; pollers like `process` exempt); (2) continue-intent extension of empty-response recovery re-prompts once when the model says it will continue but takes no action. False disables both."),
        "task_completion_guidance": F(True, "\"Finish the job\" prompt block for all models: don't stop at a stub, never fabricate output when the real path is blocked. ~80 cached tokens. False disables."),
        "parallel_tool_call_guidance": F(True, "Prompt block for all models steering independent tool calls (reads, searches, fetches, read-only commands) into one batched turn; the runtime already runs them concurrently. ~70 cached tokens. False disables."),
        "environment_probe": F(True, "Toolchain probe: surfaces Python/pip/uv/PEP-668 state in the system prompt only when something non-default is detected (no pip module, pip/python mismatch, PEP 668 without uv); zero tokens when clean. Skipped for docker/modal/ssh backends (own probe)."),
        "bot_mode_protocol": F(True, "Bot Mode teammate-messaging protocol section (silent unless desktop Bot Mode manages it)."),
        "environment_hint": F("", "Embedder-supplied text appended to the system prompt's environment-hints block, so a host wrapping Hermes (sandbox runner, managed platform) can describe proxy/credential/ mount layout without editing SOUL.md. Env HERMES_ENVIRONMENT_HINT overrides it."),
        "coding_context": F("auto", "Coding posture: on interactive coding surfaces (CLI, TUI, desktop, ACP) in a code workspace, add a coding brief + live git/workspace snapshot to the system prompt (agent/coding_context.py). \"auto\" = prompt-only when interactive AND cwd is a code workspace (toolsets untouched, messaging platforms unaffected); \"focus\" = auto + collapse toolset to the lean coding set (+ enabled MCP servers) + demote non-coding skill categories to names-only (explicit opt-in); \"on\" = force everywhere; \"off\" = disable."),
        "coding_instructions": F("", "Standing operator instructions (string or list) appended to the coding brief as an extra stable system block — project-wide workflow rules, e.g. \"Don't run tsc/lint until I approve.\" Cache-safe: takes effect next session."),
        "verify_guidance": F(True, "When verify-on-stop finds edits without fresh verification evidence, add guidance for creative UI work (no broad tsc/lint/test before visual approval) and clean-diff expectations. false = keep the evidence nudge terse."),
        "max_verify_nudges": F(3, "Max consecutive `pre_verify` \"continue\" nudges per turn (hooks can't trap the loop)."),
        "verify_on_stop": F(False, "Verification closure: after code edits in a workspace, refuse a final answer until fresh verification evidence exists or the agent explains why it can't check (bounded loop, passive ledger). False (default) because the nudges proved more noise than signal; true = force on everywhere; \"auto\" = on for interactive coding surfaces and programmatic callers, off for messaging surfaces. Doc/markdown/skill-only edits never fire."),
        "gateway_timeout_warning": F(900, "Inactivity warning (seconds), once per run before gateway_timeout; no interrupt. 0 = off."),
        "clarify_timeout": F(90, "Max seconds any surface (CLI, TUI/Desktop, messaging gateway) blocks an agent awaiting a clarify-tool reply; then it unblocks with \"[user did not respond within Xm]\". 0 or less = unlimited. Resolved by approval/clarify_gateway.py::resolve_clarify_timeout (a legacy top-level ``clarify.timeout`` still wins when explicitly set). 90s: an unanswered question must not hold the turn (and the chat) for long. A user who writes anything instead of answering cancels the question at once and their message runs."),
        "gateway_notify_interval": F(180, "\"Still working\" status interval (seconds); 0 = off. Lower = faster feedback, more noise; 180 catches spinning weak-model runs before users /restart."),
        "session_stall_timeout": F(300, "Session stall watchdog (seconds): RECOVERY notifier for an in-process AIAgent with an adapter-queued follow-up while its activity clock is stale — NOT a general stall detector (ignores startup restore, build sentinels, leases, debounce, other processes; scan cadence per AIAgent). Notify-only: tells the user to try /new. Distinct from gateway_timeout (kills the turn) and gateway_notify_interval. 0 = disable."),
        "sanitizer_heal_escalation_threshold": F(3, "Transcript-sanitiser heal escalation: after this many pre-send heal passes within a 10-minute window, log one ERROR and queue a ONE-TIME out-of-band notice pointing at /debug share or `hermes doctor` (status channel only; prompt cache untouched). 0 = no escalation (per-window WARNINGs still fire)."),
        "reconnect_attention_after": F(7200, "Seconds of continuous reconnect failure before a platform gets needs_attention flagged in gateway status (`hermes status` / fleet monitoring). Retries never stop — a signal, not a circuit breaker. 0 = disable."),
        "gateway_auto_continue_freshness": F(3600, "Freshness window (seconds) for the auto-continue note. After a crash/restart mid-run the next user message gets \"[System note: your previous turn was interrupted...]\" prepended; only when the last persisted transcript row is younger than this, so stale markers don't revive an unrelated old task. Covers gateway_timeout (1800) plus slack. 0 = always inject."),
        "gateway_startup_restore_drain_timeout": F(30, "Max seconds the gateway waits for boot auto-resume turns before releasing the startup-restore inbound gate (all inbound is QUEUED while shut, so one long resumed turn would leave every channel unanswered). On timeout the gate opens and the resume keeps running in the background; duplicate-agent protection is unaffected because the resume slot is claimed synchronously first. 0 = wait forever."),
        "gateway_startup_warmup_timeout": F(20, "Max seconds the boot turn-machinery warm-up (run_agent import graph, tool schemas + availability probes, context-file tier) may hold the inbound gate shut, so an early message isn't served with a skeleton system prompt. On timeout the gate opens and warm-up finishes in the background. 0 = disable warm-up (lazy init)."),
        "local_stream_stale_timeout": F(900, "Stale-stream ceiling (s) for local providers (Ollama, oMLX, llama-cpp) when the base stale timeout is at its 180s default, so a wedged local server eventually trips the detector instead of hanging forever. Env HERMES_LOCAL_STREAM_STALE_TIMEOUT overrides."),
        "stream_max_lifetime": F(0, "opt-in whole-stream cap in s, 0 = off (agent/stream_max_lifetime.py)"),
        "image_input_mode": F("auto", "How user-attached images reach the main model (gateway, TUI, CLI /attach). \"auto\" = native when the model reports supports_vision=True AND auxiliary.vision.provider is not explicitly set, else text; \"native\" = always attach (non-vision models error at the provider or get a last-chance text fallback); \"text\" = always pre-analyze with vision_analyze and prepend the description. vision_analyze stays a tool regardless."),
        "disabled_toolsets": F([]),
        "reasoning_overrides": F({}, "Model name (any reasonable spelling) -> effort level; overrides agent.reasoning_effort when the current model matches. Edit in config.yaml (no CLI support: dots in keys)."),
        "reasoning_echo": F(False, "Stored reasoning is replayed to every provider that can read it by default. This flag only adds the must-echo \" \" pad on reasoning-less tool-call turns, which DeepSeek, Kimi/Moonshot and Xiaomi MiMo require (auto-detected by provider name/host). Set `reasoning_echo: true` on a `model:` or `fallback_providers:` entry for a custom gateway proxying one of them. Strict providers (Mistral, Groq, Cerebras) never get the field."),
        # Turn liveness watchdog: a turn with no observable progress for `timeout_s` seconds is
        # logged, force-interrupted so the UI can retry, and its lease stops renewing so
        # stale-turn cleanup can reclaim the session even if the interrupt can't unwind a wedged
        # frame. timeout_s <= 0 disables; poll_s = sampling interval. Invalid values (NaN, Inf,
        # non-positive poll) warn and fall back to defaults. See agent/turn_liveness.py.
        "turn_liveness": {
            "timeout_s": F(600.0),
            "poll_s": F(15.0),
        },
    },
    "terminal": {
        "backend": F("local"),
        "modal_mode": F("auto"),
        "degraded_mode": F("warn", "Remote-backend connection-class failures (SSH host unreachable, Docker daemon down): \"warn\" = structured degraded tool result with reason + retry hint; \"fail\" = raise error + traceback."),
        "cwd": F(".", "Use current directory"),
        "temp_dir": F("", "Root for terminal session temp files (background logs/pid/exit files, code-exec sandboxes). Empty = TMPDIR/TMP/TEMP if set, else HERMES_HOME/cache/terminal (auto-pruned after 72h) — NOT tmpfs /tmp, which is RAM-capped and fills under load. Must be an existing absolute POSIX path; user-set paths are never auto-pruned."),
        "font_family": F("", "CSS font-family for the desktop app's xterm.js terminal (e.g. \"'CaskaydiaCoveNerdFont', monospace\"). Empty = built-in default (\"'JetBrains Mono', 'Cascadia Code', 'SF Mono', Menlo, Consolas, monospace\"). Lets users use a Nerd Font without patching the app."),
        "timeout": F(180),
        "daemon_term_grace_seconds": F(2.0, "Seconds between SIGTERM and escalated SIGKILL for host process trees (browser daemons). 0 = SIGTERM only."),
        "oneshot_completion_wait_seconds": F(600.0, "Max seconds a one-shot CLI run (-q/-Q/-z) lingers for tracked notify_on_complete background processes to finish. The dying parent owns their stdout pipes, so exiting immediately kills the delivery (e.g. Bot Mode handoff replies via message_agent / bot_relay). Plain background processes without notify_on_complete are never waited on. 0 disables."),
        "process_wait_auto_notify": F(True, "2 unchanged wait/poll -> notify_on_complete + stop; False = old polling"),
        "env_passthrough": F([], "Env vars passed into sandboxed terminal/execute_code (plus skill-declared required_environment_variables)."),
        "client_env_passthrough": F([], "Extra non-secret toolchain names a CLI/TUI client sends for its tools"),
        "sync_back_max_bytes": F(2147483648, "Remote-backend sync-back refuses to extract a downloaded state archive larger than this (bytes); raise it for a ~/.hermes tree that legitimately exceeds 2 GiB."),
        "home_mode": F("auto", "HOME for host tool subprocesses: \"auto\" = host keeps the real OS-user HOME, containers use HERMES_HOME/home; \"real\" = force real HOME; \"profile\" = force HERMES_HOME/home when it exists (strict per-profile isolation)."),
        "shell_init_files": F([], "Extra files sourced in the login shell when building the per-session env snapshot — for nvm/pyenv/asdf/PATH entries registered by files a bash login shell skips (~/.bashrc, ~/.zshrc, ~/.zprofile). Supports ~ and ${VAR}; missing files skipped. When empty and the shell is bash, ~/.profile, ~/.bash_profile, ~/.bashrc are auto-sourced in that order (see auto_source_bashrc)."),
        "auto_source_bashrc": F(True, "Source ~/.profile, ~/.bash_profile, ~/.bashrc in the snapshot login shell to capture PATH additions, functions, and aliases that `bash -l -c` misses (bash skips bashrc when non-interactive; Debian/Ubuntu ~/.bashrc short-circuits). ~/.profile and ~/.bash_profile go first because n/nvm/asdf write PATH exports there without an interactivity guard. Turn off if an rc file misbehaves when sourced non-interactively (exits on TTY check)."),
        "docker_image": F("nousresearch/hermes-sandbox:desktop", "The default sandbox for every container backend: the nikolaik/python-nodejs base (Python 3.13 / Node 26) plus a display stack, so Bot Screen, computer_use and the bot's browser run INSIDE the sandbox and the pane can watch them (see bot_desktop)."),
        "docker_forward_env": F([]),
        "docker_env": F({}, "Exact key-value env pairs set inside Docker containers (unlike docker_forward_env, which reads host values) — useful under systemd without the user's shell env. Example: {\"SSH_AUTH_SOCK\": \"/run/user/1000/ssh-agent.sock\"}"),
        "modal_image": F("nousresearch/hermes-sandbox:desktop"),
        "daytona_image": F("nousresearch/hermes-sandbox:desktop"),
        "vercel_image": F("vercel/sandbox/universal:latest", "vercel_sandbox backend only: a Vercel-managed or VCR image"),
        "vercel_runtime": F("", "deprecated by Vercel; a legacy runtime pin (node24 | node22 | python3.13) overrides vercel_image"),
        "container_cpu": F(1, "Container limits (docker, modal, daytona, vercel_sandbox, container plugin backends; not local/ssh)."),
        "container_memory": F(5120, "MB (default 5GB)"),
        "container_disk": F(51200, "MB (default 50GB)"),
        "container_persistent": F(True, "Persist filesystem across sessions"),
        "docker_volumes": F([], "Docker volume mounts, \"host_path:container_path\" (docker -v syntax), e.g. [\"/home/user/.hermes/cache/documents:/output\"]. For gateway MEDIA delivery, write to /output/... inside Docker and emit the host-visible path in MEDIA:, not the container one."),
        "docker_mount_cwd_to_workspace": F(False, "mount host cwd at /workspace (weakens isolation)"),
        "docker_network": F(True, "false = --network=none, no network access from commands"),
        "docker_extra_args": F([], "Extra flags passed verbatim to docker run"),
        "docker_shm_size": F("1g", "/dev/shm size for the Docker sandbox. Docker's 64 MB default silently breaks Chromium/Playwright and PyTorch DataLoader workers; tmpfs is lazily allocated so the higher ceiling is free until used. \"\" or \"0\" = omit the flag (Docker default)."),
        "docker_run_as_host_user": F(False, "Run the container as the host uid:gid (`--user`) so files written to bind mounts (docker_volumes, persistent workspace, mounted cwd) are owned by you, not root. Off by default for images whose entrypoints must start as root (e.g. the bundled Hermes image, which drops to `hermes` via s6-setuidgid). When on, SETUID/SETGID caps are omitted."),
        "docker_snap_compat": F(False, "Snap-packaged Docker under AppArmor (Ubuntu cloud images; LP) refuses to exec anything under `--init` or `--security-opt no-new-privileges` (\"operation not permitted\"). True drops those two flags; every other hardening stays."),
        "docker_shared_container_key": F("", "Trusted profiles sharing one Docker container identity; empty = per-profile boundary."),
        "persistent_shell": F(True, "SSH: carry exported env vars between commands (cwd always carries). false = every command starts from the login env, profile functions included. Local: TERMINAL_LOCAL_PERSISTENT."),
    },
    "web": {
        "backend": F("", "shared fallback — applies to both search and extract"),
        "search_backend": F("", "per-capability override for web_search (e.g. \"searxng\")"),
        "extract_backend": F("", "per-capability override for web_extract (e.g. \"native\")"),
        "extract_char_limit": F(15000, "per-page char budget for web_extract; larger pages truncate, full text kept in cache/web"),
        "keyless_fallback": F(True, "Keyless free-tier ring: with NO web backend configured or keyed, web_search/web_extract rotate round-robin across exa, parallel, firecrawl, keenable public free tiers, failing over on rate limits. Never pre-empts a configured/keyed backend. false = disable."),
        "keyless_rescue": F(True, "One-shot rescue: when the chosen/keyed backend fails a call, THAT call retries once on the keyless ring; the next call tries the chosen backend again (no sticky failover). Off when keyless_fallback is false."),
        "provider_tier": F({}, "Per-vendor tier for vendors with both a keyless free endpoint and a keyed paid path (exa, parallel, firecrawl, keenable; tavily is opt-in keyless via `hermes tools`, not a ring member). Set by the `hermes tools` picker. \"free\" = always anonymous endpoint even with a key; \"paid\" = always keyed (missing key = error; vendor excluded from the ring); unset = keyed when the key is present, else the ring."),
        "cache_enabled": F(True, "TTL caching for web_search + web_extract: repeat searches (same query + provider) within the TTL come from an in-process memo; repeat extracts from the cache/web store. Concurrent identical searches coalesce into one vendor request. Only successes cached."),
        "cache_ttl_minutes": F(20),
        "cache_exempt_hosts": F([], "Hosts always fetched live, never from the extract cache (staging deploys, tunnel URLs, preview builds). Entries match exactly, as \"*.wildcard\", or as a domain suffix (\"mysite.dev\" also covers \"preview.mysite.dev\"). localhost/private IPs always exempt."),
    },
    "browser": {
        "inactivity_timeout": F(120, "REMOVAL NOTE: `backend` (built-in browser_* tools vs browser_exec), `snapshot_threshold`, `record_sessions`, `allow_unsafe_evaluate` and `restrict_evaluate` left with the built-in browser tools; browser_exec is the only core browser. Config v52 drops `backend` (an `off` gets a one-time notice) and copies AGENT_BROWSER_* from .env to the keys below; other user values stay untouched."),
        "command_timeout": F(30, "Seconds a local Chromium launch may take to open its DevTools port; a launch always waits at least 120 s (a cold first start unpacks the profile)."),
        "headed": F(False, "headed: visible Chromium window (local); skips per-turn cleanup, idle reaper still applies"),
        "allow_private_urls": F(False, "legacy security.allow_private_urls; local/sidecar Chromium ignore it"),
        "engine": F("auto", "Local browser engine. \"auto\" = Chromium; \"lightpanda\" = `lightpanda serve` per session (faster navigation, no screenshots); \"chrome\" is read as \"auto\". Ignored while a cloud provider, cdp_url or use_real_profile is active."),
        "executable_path": F("", "Chromium binary for local sessions. \"\" = pm's chromium (`hermes pm install chromium`), the Docker image's build, else a system chromium where pm builds none (Termux)."),
        "user_data_dir": F("", "Persistent Chromium profile directory shared by local sessions; \"\" = a fresh throwaway profile per session."),
        "chromium_args": F([], "extra Chromium flags for local sessions, e.g. [\"--lang=de\"]"),
        "auto_local_for_private_urls": F(True, "Cloud provider: LAN/localhost URLs open in a local Chromium (ignores allow_private_urls; False refuses)"),
        "cdp_url": F("", "persistent CDP endpoint for attaching to an existing Chromium/Chrome"),
        "use_real_profile": F(False, "Consent to browse with the user's REAL logins locally: runs on a Hermes-managed SNAPSHOT of the ACTIVE default-Chromium profile (Local State -> profile.last_used; cookies, logins, prefs copied and re-synced per fresh session) driven by Hermes' packaged Chromium. The snapshot dir sidesteps Chrome 136+'s default-profile debugging block and never contends with the running browser. Turning off deletes ~/.hermes/browser-profile/ so credentials don't outlive consent. Chromium-family only; a profile that can't be copied (Firefox default, Windows browser holding its cookies) gives a fresh, signed-out browser plus a note saying why. Also gates the browser_exec `local` arg (real-profile session under a cloud backend). Desktop Settings -> Browser."),
        "real_profile_autoclose": F(False, "Windows only: a running Chrome/Edge/Brave locks its cookie DB (the last snapshot is reused; with none yet, a fresh browser runs). When on, the agent ASKS first; on approval it runs `hermes browser close-profile` (kills that profile's browser tree, unsaved tabs lost) so a new session can copy it; no auto-kill. No effect on macOS/Linux, where a running browser only locks the password/autofill DBs, which are skipped (cookies still copy)."),
        "real_profile_pin": F("", "Pin WHICH source profile directory is snapshotted for real-profile browsing (e.g. \"Profile 2\"). Empty = browser's last-used profile, which on multi-profile machines can hand the agent the wrong identity. A pin naming a missing directory never falls back to another profile: the session gets a fresh browser without the user's logins."),
        "dialog_policy": F("must_respond", "CDP supervisor: dialog + frame detection over a persistent WebSocket; active only with a CDP-capable backend (Browserbase, or local Chrome via /browser connect). See apps/docs/content/en/developer-guide/browser-supervisor.md. must_respond | auto_dismiss | auto_accept"),
        "dialog_timeout_s": F(300, "safety auto-dismiss after N seconds under must_respond"),
        "camofox": F({}, "Read by the `camofox` catalog plugin (Camofox left core). An empty free-form mapping, so `hermes config set browser.camofox.<key>` is accepted and user values are never stripped."),
    },
    # Stale git worktree lifecycle (`hermes -w`, `/worktree new`, subagent isolation, Desktop).
    # The sweep runs at `hermes -w` startup and every 6h from the cron ticker over every repo
    # Hermes made a worktree in. Trees idle past their tier (hermes-*/subagent-* 24h, named 72h)
    # that are clean and merged are removed; dirty or unpushed ones are archived to
    # refs/hermes/archive/<tree> first (`hermes worktree restore <name>`). Live trees and Kanban
    # t_<hex> trees are never touched.
    "worktrees": {
        "archive_dirty": F(True, "false = never remove a dirty/unpushed tree (the pre-archive behaviour)"),
        "archive_max_file_mb": F(50, "Untracked files larger than this (MB) are not archived, so a tree holding one is kept."),
        "archive_retention_days": F(30, "The sweep deletes archive refs older than this many days. 0 keeps them forever."),
        "max_total_gb": F(0, "Optional size budget (GB) for idle trees: past it the oldest idle trees are archived and removed first. Live, young and Kanban trees are never counted or touched. 0 = off."),
        "install_state_retention_days": F(14, "installs/<key> of a missing checkout, unused this long, goes; 0 = never"),
    },
    # Filesystem checkpoints: snapshot the working directory once per turn (on the first
    # write_file/patch call); restore with /rollback. Opt-in via `hermes chat --checkpoints` or
    # enabled=True (most users never use /rollback). Single shared shadow store with real
    # pruning.
    "checkpoints": {
        "enabled": F(False),
        "max_snapshots": F(20, "Max checkpoints per working directory; enforced by ref rewrite + GC of older commits."),
        "max_total_size_mb": F(500, "Hard ceiling on total ~/.hermes/checkpoints/ size (MB); the oldest checkpoint per project is dropped round-robin until under the cap. 0 disables."),
        "max_file_size_mb": F(10, "Skip files larger than this (MB) when staging (datasets, model weights). 0 = no filter."),
        "auto_prune": F(True, "Background sweep (CLI helper thread / gateway housekeeping tick, at most once per min_interval_hours; never on the startup path — its git gc can block for tens of seconds): deletes projects whose last_touch is older than retention_days, GCs the shared store when refs moved, enforces max_total_size_mb, deletes legacy-* archives older than retention_days. It NEVER deletes orphans (workdir missing on disk) — a missing workdir may just be an unmounted volume/VPN, and an unattended sweep must not guess. Orphans: `hermes checkpoints prune` (`--keep-orphans` to skip)."),
        "retention_days": F(7),
        "min_interval_hours": F(24),
    },
    "context_file_max_chars": F(None, "Hard cap (chars) for one auto-loaded context file (SOUL.md, AGENTS.md, CLAUDE.md, .hermes.md, .cursorrules) before head/tail truncation. null = scale with the model's context window (floor 20K, ceiling 500K); a positive int pins a fixed cap. Separate from read_file limits.", kind=Kind.INT),
    "context_file_read_timeout": F(5.0, "Seconds to wait for a single context file read before skipping it with a warning. Guards startup against network-backed filesystems (iCloud Drive, OneDrive, NFS) that can block a cold read."),
    "file_read_max_chars": F(100000, "Max chars per read_file call; larger reads are rejected with offset+limit guidance. 100K chars ≈ 25–35K tokens."),
    "mcp_discovery_timeout": F(1.5, "Seconds the first agent build waits for background MCP discovery before snapshotting its tool list. Returns the instant discovery completes (no MCP servers → ~0s); the bound only bites when a server is still connecting. Turn-1 latency knob only: a server that misses it is picked up by the between-turns refresh (agent/turn_context.py), so keep it small — a dead server adds this much to first-response latency."),
    "mcp_single_query_discovery_timeout": F(15.0, "Same bound for single-query mode (``hermes -q/-z``). With only ONE turn there is no between-turns refresh, so a server that misses the window is invisible for the whole session; the larger bound lets slow cold-start servers (npx, uvx, remote HTTP) land. Reachable servers still only wait their real handshake time."),
    # MCP runtime behavior (distinct from mcp_servers: definitions and auxiliary.mcp).
    "mcp": {
        "auto_reload_on_config_change": F(True, "Auto-reload MCP connections when config.yaml's mcp_servers changes (CLI watcher). Every reload rebuilds the tool surface and INVALIDATES the provider prompt cache (next message re-sends the full prefix) — costly on long-context models. When false the watcher still detects the change and prints /reload mcp guidance."),
        "discovery_concurrency": F(4, "Max MCP servers connected (and their stdio child trees spawned) at once per discovery pass — at boot, on /reload mcp and on the config watcher's reconcile. Unbounded, a config with N servers spawns N process trees in the same instant (RAM/CPU spike, 429 fan-out on multi-profile fleets). 0 = unlimited."),
    },
    # Tool-output truncation. max_bytes: terminal_tool output cap in chars (head+tail kept;
    # 50_000 ≈ 12-15K tokens). max_lines: max `limit` one read_file call may request before
    # clamping. max_line_length: per-line cap in read_file's line-numbered view (chars).
    "tool_output": {
        "max_bytes": F(50000),
        "max_lines": F(2000),
        "max_line_length": F(2000),
    },
    # Tool loop guardrails: warnings and the identical-call steer (not run again, turn
    # continues) are on everywhere; hard_stop_enabled only governs the same_tool_failure turn
    # halt.
    "tool_loop_guardrails": {
        "warnings_enabled": F(True),
        "hard_stop_enabled": F(False),
        "non_interactive_hard_stop_enabled": F(True, "Unattended gateway/cron platforms halt on same_tool_failure by default (nobody can /stop a model that ignores warnings); interactive cli/tui/desktop/acp stay warning-only there."),
        "warn_after": {
            "exact_failure": F(2),
            "same_tool_failure": F(3),
            "idempotent_no_progress": F(2),
        },
        "hard_stop_after": {
            "exact_failure": F(5),
            "same_tool_failure": F(8),
            "idempotent_no_progress": F(5),
        },
        # Per-turn hard ceilings for runaway-prone tools; counters reset every turn, always on
        # regardless of the thresholds above. Dozens of searches/subagents in ONE turn is
        # already pathological, hence low defaults. 0 = unlimited.
        "loop_caps": {
            "max_web_searches": F(50, "web_search calls per turn"),
            "max_subagents": F(50, "subagents spawned per turn"),
        },
    },
    "compression": {
        "enabled": F(True),
        "checkpoint_required": F(False, "checkpoint_required: fail closed before lossy compaction unless an active memory provider confirms checkpoint API compatibility and completes the checkpoint."),
        "progress_notices": F(False, "progress_notices: when True, routine compression progress statuses (compacting/ preflight/pre-API/idle/retry) reach chat gateways instead of being filtered as noise. Failure notices and manual /compress feedback are always visible."),
        "threshold": F(0.5, "threshold: compress when context usage exceeds this ratio. Models with windows below 512K are floored at 0.75 (raise-only) so compaction doesn't fire with half the window free; set above 0.75 to override the floor."),
        "threshold_tokens": F(None, "threshold_tokens: optional absolute token cap — when set, compression triggers at the lower of the ratio threshold and this count. Clamped to the model's context length. Off by default: no single count suits windows from 64K to 1M+, so the ratio decides.", kind=Kind.INT),
        "target_ratio": F(0.2, "\"progress_notices\": False, # opt-in: when True, routine compression fraction of threshold to preserve as recent tail"),
        "tail_mode": F("lean", "tail_mode: \"lean\" = clamped 2.5%-of-window tail (10K floor / 25K cap) plus chunked digests, anchor index, verbatim user messages and session_search pointers in the summary (~3x fewer retained tokens; a few extra summarizer calls at the boundary). \"legacy\" = 0.20×threshold verbatim tail (100-240K tokens on big windows)."),
        "protect_last_n": F(20, "protect_last_n: minimum recent messages kept uncompressed, honoured up to a small count floor; the verbatim tail is otherwise token-bounded and never above 20% of the window."),
        "min_tail_user_messages": F(1, "min_tail_user_messages: REAL (actionable) user messages guaranteed to survive in the tail. 1 = single last-user anchor; raise (e.g. 3) when bulky tool outputs fill the tail budget."),
        "max_attempts": F(3, "max_attempts: retry rounds before a turn gives up with \"max compression attempts reached\". Raise (e.g. 6) for tool-schema-heavy sessions. Validated >= 1, cap 10."),
        "proactive_prune_tokens": F(0, "proactive_prune_tokens: opt-in trigger (tokens) for the deterministic no-LLM tool-result prune, independent of `threshold` (which rarely fires on large windows, so old tool output is re-sent every turn); e.g. 48000 reclaims early. 0 = off. Tail protected by `protect_last_n`. Built-in compressor only. Each committed prune rewrites sent history and breaks the prompt-cache prefix — the min_reclaim gate below keeps those breaks episodic."),
        "proactive_prune_min_result_chars": F(8000, "Prune's summarize pass only touches tool results larger than this (chars); clamped >= 200 so a generated summary can't be re-summarized."),
        "proactive_prune_min_reclaim_tokens": F(4096, "A prune only commits when it reclaims at least this many tokens, then waits for a trigger-sized runway to regrow before rearming. 0 = no minimum-savings gate."),
        "micro_compact": F(False, "micro_compact: opt-in — after each turn fold the oldest un-absorbed exchange into a rolling summary, amortizing compression cost. Off by default because every pass rewrites sent history and breaks the prompt-cache prefix EVERY turn; enable only if the amortized stall beats the cached-prefix discount. See apps/docs/content/en/developer-guide/micro-compaction.md."),
        "micro_compact_every_n_turns": F(1, "Cadence: run a pass every Nth completed turn (1 = one cache break per turn, 5 = a fifth of the breaks). Clamped >= 1; ignored unless micro_compact is true."),
        "micro_compact_defrag_threshold_tokens": F(2000, "Once the rolling summary exceeds this many tokens, the next pass re-summarizes it."),
        "hygiene_hard_message_limit": F(5000, "Gateway session-hygiene force-compress threshold, by message count."),
        "hygiene_timeout_seconds": F(30, "Max seconds the gateway waits for pre-agent hygiene compression WITHOUT forward progress. Inactivity budget: a slow model still streaming tokens extends the wait."),
        "hygiene_total_ceiling_seconds": F(600, "Absolute cap on the hygiene wait even while tokens are moving (bounds a trickle stream). Clamped >= hygiene_timeout_seconds."),
        "hygiene_failure_cooldown_seconds": F(300, "skip repeated failed hygiene attempts"),
        "hygiene_max_turn_hold_seconds": F(10, "Max seconds an ARRIVING user turn is held while a streaming hygiene summary finishes; bounds user-visible latency (keep under chat idle timeouts, Telegram ~30s). On expiry the turn proceeds uncompressed; the detached worker keeps its watermark-fenced commit, so the summary is adopted at the next safe boundary."),
        "context_timeout_seconds": F(120, "Inactivity budget for in-agent compress_context (loop, /compress, preflight); same progress-aware semantics as hygiene_timeout_seconds. 0 = disable the owned wrapper (callers passing commit_fence, e.g. gateway hygiene, never use it). Floored at the auxiliary compression request timeout (auxiliary.compression.timeout, min 300s): the host never judges silence before the summary request itself would time out."),
        "context_total_ceiling_seconds": F(600, "Absolute cap on the *pre-commit* compress_context wait (summary/stream phase) even while tokens move. Clamped >= context_timeout_seconds when that is > 0. A started SessionDB commit is never abandoned: past the ceiling it is logged (WARNING, then ERROR) and surfaced on the warning channel while the host keeps waiting."),
        "protect_first_n": F(3, "Non-system head messages always kept verbatim, in ADDITION to the (always protected) system prompt. 0 = pin nothing but system prompt + summary + tail."),
        "abort_on_summary_failure": F(False, "When True, auto-compression whose summary fails (aux error / non-JSON / timeout) aborts instead of dropping the middle with a \"summary unavailable\" placeholder; the session freezes at its size until /compress (bypasses the cooldown) or /new."),
        "codex_gpt55_autoraise": F(True, "(Historical key name.) When True, gpt-5.4/5.5/5.6 and gpt-6 Astra (any slug containing \"astra\" without \"900k\") on the ChatGPT Codex OAuth route raise their compaction trigger to 85%: Codex hard-caps them at a 272K window, so the global 50% would compact at ~136K. False = global `threshold`. Only that route; the same models via OpenAI direct, OpenRouter or another relay keep the global value."),
        "codex_gpt55_autoraise_notice": F(True, "Show the one-time autoraise banner; False keeps the autoraise, hides the notice."),
        "codex_app_server_auto": F("native", "Codex app-server thread compaction mode. The codex agent owns the thread context, so Hermes' summarizer cannot shrink it. native = codex decides; hermes = Hermes' threshold triggers thread/compact/start; off = never auto-trigger."),
        "codex_responses_native": F(False, "Opt in to OpenAI server-side compaction on the Responses API. Only gpt-5.6-family on api.openai.com or the Codex backend; local compression stays as fallback."),
        "codex_responses_compact_threshold": F(None, "Absolute server compaction trigger (input tokens). None follows the local trigger with a safety margin; explicit values only clamp downward so the server goes first.", kind=Kind.INT),
        "in_place": F(True, "in_place: compaction rewrites the message list and system prompt WITHOUT rotating the session id (no parent_session_id chain, no `name #N` renumbering), avoiding the session-rotation bug cluster. Pre-compaction turns are soft-archived under the same id (active=0, compacted=1) — still session_search-able. False = legacy rotating-compaction path."),
        "model_thresholds": F({}, "Per-model threshold overrides: keys substring-match the model name (longest wins), values replace the global `threshold`, e.g. {\"glm-5.2\": 0.40}. Prefix a key with \"<provider>:\" to scope it to one route ({\"openai-codex:astra\": 0.85} leaves Astra on OpenRouter/Nous at the global value). The <512K floor (0.75) still applies raise-only on top."),
        "idle_compact_after_seconds": F(0, "Opt-in idle compaction (0 = off): a session resuming after this many idle seconds compacts up front, before the first reply. Time-based complement to `threshold`; skipped when already at/below threshold × target_ratio; honors the same cooldown/anti-thrash/lock guards. Example: 1800 = 30 min."),
        "prepare_ahead": F(False, "Opt-in: write the next summary in the background near the trigger; compaction uses (or waits for) it if it still covers the same messages."),
    },
    # Anthropic prompt caching (Claude via OpenRouter or native API). cache_ttl: "auto"
    # (default) | "5m" | "1h" (auto = 1h for human-paced sessions — cli/tui/desktop/messaging —
    # and 5m for subagent, cron, oneshot, webhook, kanban, api_server, tool, batch, curator);
    # falsy ("off", null, ...) disables caching. route_ttl_ceilings {<provider>: "5m"|"1h"}
    # overrides a profile's prompt_cache_max_ttl.
    "prompt_caching": {
        "cache_ttl": F("auto", nullable=True),
        "route_ttl_ceilings": F({}),
    },
    # OpenRouter settings. response_cache: X-OpenRouter-Cache header — identical requests return
    # cached responses at zero billing; independent of Anthropic prompt caching.
    # response_cache_ttl: seconds (1-86400), only used when response_cache is on.
    # min_coding_score (0.0-1.0): pareto-code router knob, applied only when model.model is
    # "openrouter/pareto-code"; higher = stronger/pricier coders, 0.65 = mid-tier, "" = let
    # OpenRouter pick the strongest. Docs:
    # openrouter.ai/docs/guides/routing/routers/pareto-router
    "openrouter": {
        "response_cache": F(True),
        "response_cache_ttl": F(300),
        "min_coding_score": F(0.65),
    },
    # AWS Bedrock; only used when model.provider is "bedrock".
    "bedrock": {
        "region": F("", "empty = AWS_REGION env var → us-east-1"),
        "discovery": {
            "enabled": F(True, "auto-discover models via ListFoundationModels"),
            "provider_filter": F([], "restrict to these providers, e.g. [\"anthropic\", \"amazon\"]"),
            "refresh_interval": F(3600, "cache discovery results (seconds)"),
        },
        # Bedrock Guardrails: create one in the console, then set ID and version.
        # https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails.html
        "guardrail": {
            "guardrail_identifier": F("", "e.g. \"abc123def456\""),
            "guardrail_version": F("", "e.g. \"1\" or \"DRAFT\""),
            "stream_processing_mode": F("async", "\"sync\" | \"async\""),
            "trace": F("disabled", "\"enabled\" | \"disabled\" | \"enabled_full\""),
        },
    },
    # Auxiliary model config — provider/model per side task. provider "auto" = auto-detect;
    # empty model = provider's default aux model; all tasks fall back to
    # openrouter:google/gemini-3-flash-preview when the configured provider is unavailable.
    # extra_body is forwarded verbatim as request body fields for that task, e.g. OpenRouter
    # routing prefs / Pareto Code floor: auxiliary: compression: extra_body: provider: {order:
    # [anthropic, google], sort: throughput} # or price | latency plugins: [{id: pareto-router,
    # min_coding_score: 0.5}] Each task is independent — main-agent provider_routing and
    # openrouter.min_coding_score do NOT propagate to aux calls by design.
    "auxiliary": {
        "transient_retries": F(2, "Same-provider retries for a transient blip (reset/timeout/5xx/408) on ANY aux call before falling back; clamped [0,6]. Matters for pinned calls (MoA advisors) where provider fallback is not meaningful recovery."),
        "free_only": F(False, "When true, the auto-chain's OpenRouter step is skipped unless the fallback model ends in \":free\" — a PAID lane is never used for background aux traffic even with OPENROUTER_API_KEY set."),
        "openrouter_model": F("", "Override the auto-chain's OpenRouter fallback model (default google/gemini-3.6-flash, PAID). Pair e.g. \"nvidia/nemotron-3-ultra-550b-a55b:free\" with free_only: true. A one-time WARNING is logged whenever a non-\":free\" model is engaged."),
        "stream_only_base_urls": F([], "Endpoints that reject NON-streaming chat (HTTP 400): aux calls are sent with stream=True and aggregated. Case-insensitive URL substrings; some vendor endpoints are always stream-only."),
        # Per-task blocks share one shape (_aux): provider "auto" = inherit the main model;
        # base_url overrides provider; api_key falls back to OPENAI_API_KEY (OpenAI hosts only);
        # reasoning_effort: none|minimal|low|medium|high|xhigh|max|ultra ("" = provider
        # default); extra_body = OpenAI-compatible request fields. Vision: download_timeout =
        # image HTTP download (s).
        "vision": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(120),
            "extra_body": F({}),
            "reasoning_effort": F(""),
            "download_timeout": F(30),
        },
        # web_extract, session_search, skills_hub: no aux LLM any more, leftover blocks are
        # ignored. Compression: raise timeout for local models. no_progress_timeout: seconds a
        # streamed call goes without a substantive chunk before it fails fast into
        # retry/fallback; None = built-in 60s default. Independent of "timeout" (the overall
        # request budget).
        "compression": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(120),
            "extra_body": F({}),
            "reasoning_effort": F(""),
            "no_progress_timeout": F(None),
        },
        # classifier — a fast/cheap model is recommended
        "approval": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(30),
            "extra_body": F({}),
            "reasoning_effort": F(""),
        },
        # /review reviewer: a full subagent on the async delegation rail, credentials resolved
        # like delegation.provider pins. "auto" + "" = main agent's model. api_mode forces
        # transport: chat_completions | anthropic_messages | codex_responses.
        "review": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "api_mode": F("", kind=Kind.TEXT),
        },
        "mcp": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(30),
            "extra_body": F({}),
            "reasoning_effort": F(""),
        },
        # prefer_fast_model opts in to the provider fast tier; auto otherwise = main model.
        "title_generation": {
            "enabled": F(True),
            "model_upgrade_enabled": F(True, "False = keep the instant derived title, never call a model"),
            "provider": F("auto", "session_search no longer uses an aux LLM; leftover auxiliary.session_search is ignored.", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "prefer_fast_model": F(False),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(30),
            "extra_body": F({}),
            "reasoning_effort": F(""),
            "language": F(""),
        },
        "memory_query_rewrite": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(8),
            "extra_body": F({}),
        },
        "tts_audio_tags": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(30),
            "extra_body": F({}),
            "reasoning_effort": F(""),
        },
        # agent/voice_turn_route.py; off = lowest valid
        "voice_chat": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(120),
            "extra_body": F({}),
            "reasoning_effort": F("none"),
        },
        # Kanban: triage_specifier expands a Triage one-liner into a spec; kanban_decomposer a
        # JSON graph.
        "triage_specifier": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(120),
            "extra_body": F({}),
            "reasoning_effort": F(""),
        },
        "kanban_decomposer": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(180),
            "extra_body": F({}),
            "reasoning_effort": F(""),
        },
        # 1-2 sentence profile blurb; short, cheap
        "profile_describer": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(60),
            "extra_body": F({}),
            "reasoning_effort": F(""),
        },
        # /goal satisfaction + contract drafting; JSON calls
        "goal_judge": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(60),
            "extra_body": F({}),
            "reasoning_effort": F(""),
        },
        # Group Chat routing "auto": who answers; fast/cheap model OK
        "group_router": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(20),
            "extra_body": F({}),
            "reasoning_effort": F(""),
        },
        # Curator skill-usage review can take minutes on reasoning models (umbrellas over
        # hundreds of skills); route cheaper via `hermes model` → auxiliary → Curator.
        "curator": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(600),
            "extra_body": F({}),
            "reasoning_effort": F(""),
        },
        # important-mail 0-10 scorer; high-volume, small model fine
        "monitor": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(60),
            "extra_body": F({}),
            "reasoning_effort": F(""),
        },
        # Post-turn self-improvement fork (save memory / patch skill). "auto" = main model
        # replaying the full conversation (warm cache); other models replay a compact digest
        # (~3-5x cheaper). enabled=false skips auto spawns (/refine still works). An explicit
        # max_input_tokens caps the SUM of replayed input tokens over the review loop
        # (iterations capped at 16); the loop stops before crossing it. When unset, the runtime
        # derives a budget from the active model context window. <= 0 = unlimited.
        # reasoning_effort is IGNORED while the review stays on the main model: the fork
        # inherits the conversation's reasoning config verbatim so its request bytes keep the
        # parent's warm prompt-cache prefix. Set provider/model below to route the review to
        # another model if you want a different effort level; a one-time warning says so when
        # the key is set.
        "background_review": {
            "enabled": F(True),
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(120),
            "extra_body": F({}),
            "reasoning_effort": F(""),
        },
        # No reasoning_effort on MoA blocks by design — configured PER SLOT in the preset
        # (moa.presets.<name>.reference_models[].reasoning_effort /
        # aggregator.reasoning_effort).
        "moa_reference": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(900),
            "extra_body": F({}),
        },
        "moa_aggregator": {
            "provider": F("auto", kind=Kind.TEXT),
            "model": F("", kind=Kind.TEXT),
            "base_url": F("", kind=Kind.TEXT),
            "api_key": F("", kind=Kind.TEXT, secret=True),
            "timeout": F(900),
            "extra_body": F({}),
        },
    },
    "display": {
        "compact": F(False),
        "personality": F(""),
        "resume_display": F("full"),
        "resume_exchanges": F(10, "Recap tuning for /resume and startup resume. max user+assistant pairs to show"),
        "resume_max_user_chars": F(300, "truncate user message text"),
        "resume_max_assistant_chars": F(200, "truncate non-last assistant text"),
        "resume_max_assistant_lines": F(3, "truncate non-last assistant lines"),
        "resume_skip_tool_only": F(True, "Skip tool-call-only assistant entries in the recap so it isn't dominated by `[2 tool calls: ...]` lines; False shows them inline."),
        "busy_input_mode": F("interrupt", "interrupt | queue | steer"),
        "busy_steer_ack_enabled": F(True, "steer mode: false hides only the \"Steered into current run\" bubble; steering itself still happens."),
        "cli_multiline_shortcuts": F(True, "Classic CLI multiline beyond Alt+Enter: Ctrl+J newline, trailing backslash+Enter continues, Shift+Enter reported distinctly. False restores the c-j submit fallback for POSIX PTYs whose plain Enter arrives as LF."),
        "interface": F("cli", "`hermes`/`hermes chat` launches \"cli\" (prompt_toolkit REPL) | \"tui\" (Ink); --cli, --tui, HERMES_TUI=1 win. cli_layout = the REPL's look: \"modern\" (glyph rows, status under the composer) | \"classic\" (boxed panels)."),
        "cli_layout": F("modern", "`hermes`/`hermes chat` launches \"cli\" (prompt_toolkit REPL) | \"tui\" (Ink); --cli, --tui, HERMES_TUI=1 win. cli_layout = the REPL's look: \"modern\" (glyph rows, status under the composer) | \"classic\" (boxed panels)."),
        "tui_native": F(False, "Native TUI uses the terminal's primary buffer and scrollback instead of the custom alternate-screen viewport. Flags win: `--native` / `--tui-native` and `--cli`."),
        "tui_auto_resume_recent": F(False, "`hermes --tui` auto-resumes the most recent human-facing session (like `hermes -c`). HERMES_TUI_RESUME=<id> always wins."),
        "resume_last_session": F(True, "Desktop reopens the last chat/page on cold start (also in Settings → Appearance)."),
        "tui_agents_nudge": F(True, "One-time TUI hint (\"subagents working · /agents to watch live\") on first delegation."),
        "bell_on_complete": F(False),
        "bell_on_prompt": F(False, "bell when a blocking prompt opens (clarify/approval/sudo)"),
        "program_status": F(True, "OSC 7501 status & OSC 7577 resume reports"),
        "program_resume": F(True, "OSC 7501 status & OSC 7577 resume reports"),
        "show_reasoning": F(True, "Stream reasoning live before the response; otherwise thinking models show a bare spinner."),
        "reasoning_full": F(False, "Post-response \"Reasoning\" recap collapses to 10 lines; true prints it all (live streaming is always full)."),
        "memory_notifications": F("on", "Background self-improvement notices in chat: \"off\" (review still runs) | \"on\" (generic \"💾 Memory updated\") | \"verbose\" (content preview). Per-platform via display.platforms.<platform>.memory_notifications."),
        "background_process_notifications": F("concise", "Gateway notices when a terminal(background=true) process finishes: \"concise\" (one line; failures append an output tail) | \"all\" (running updates + final raw output) | \"result\" (final raw only) | \"error\" (raw only on non-zero exit) | \"off\"."),
        "streaming": F(False),
        "timestamps": F(False, "message timestamps (CLI labels, TUI rows, desktop transcript)"),
        "timestamp_format": F("%H:%M", "strftime format, e.g. \"%b-%d %H:%M\""),
        "final_response_markdown": F("strip", "render | strip | raw"),
        "persistent_output": F(True, "Preserve recent classic-CLI output across Ctrl+L, /redraw and resize clears; disable if an emulator misbehaves with replayed scrollback."),
        "persistent_output_max_lines": F(200),
        "cli_rebuild_scrollback_on_redraw": F(False, "Also clear terminal scrollback on classic-CLI full redraw/resize recovery; enable when a terminal/tmux stack stamps stale prompt chrome into scrollback."),
        "persist_prompts": F(True, "one-line scrollback summary of resolved approval/clarify prompts"),
        "inline_diffs": F(True, "inline diff previews for write_file/patch/skill_manage"),
        "inline_images": F("auto", "CLI/TUI transcript images (attachments, tool results): auto|kitty|iterm|unicode|off"),
        "file_mutation_verifier": F(True, "Append a one-line advisory to the final response when a write_file/patch failed this turn and was never superseded by a successful write to the same path (catches \"half the parallel patches failed, model claims success\")."),
        "credits_notices": F(True, "Nous credits status-bar notices (usage bands, grant-spent, depleted/restored). False mutes them; balance data and /usage keep working."),
        "turn_completion_explainer": F(True, "Append a one-line explanation when a turn ends with no usable reply (empty after retries, truncated stream, pending tool result, iteration/budget limit) instead of the bare \"(empty)\" sentinel."),
        "show_cost": F(False, "$ cost in the status bar"),
        "battery": F(False, "battery read-out first in status bar; no-op w/o battery"),
        "focus_view": F(False, "Focus view (/verbose focus): display-only. Pins tool_progress to \"off\", reports per-turn hidden-line count, pins a \"focus\" status segment. focus_saved_tool_progress holds the mode /verbose focus off restores. Never affects what the model sees (focus_view.py)."),
        "focus_saved_tool_progress": F("all"),
        "skin": F("default"),
        "language": F("en", "UI language for static messages (approval prompts, some gateway slash replies); not agent responses/logs/tool outputs. en, zh, ja, de, es, fr, tr, uk; unknown → en."),
        "tui_status_indicator": F("kaomoji", "TUI busy indicator: kaomoji | emoji | unicode (braille) | ascii. `/statusbar indicator <style>`."),
        "cli_refresh_interval": F(1.0, "Seconds between idle prompt_toolkit redraws in the classic CLI; keeps wall-clock status-bar read-outs ticking and the bottom chrome from going stale. 0 disables it if it fights terminal auto-scroll in non-fullscreen mode."),
        "vim_mode": F(False, "Vi/vim keybindings in the CLI input composer (config-only, no slash command). Off by default, preserving prompt_toolkit's standard emacs bindings."),
        # CLI: submitted user-message lines echoed to scrollback
        "user_message_preview": {
            "first_lines": F(2),
            "last_lines": F(2),
        },
        "interim_assistant_messages": F(True, "Gateway: natural mid-turn assistant status messages. Desktop: keep mid-turn narration between tool calls instead of collapsing to the final message."),
        "suppress_warning_notifications": F(False, "Engine warning/failure notifications stay visible unless an operator opts in. Does not suppress task results, manual commands, or existing logs."),
        "show_commentary": F(True, "Codex Responses commentary channel: true delivers completed commentary as mid-turn interim updates; false routes it to reasoning (visible only with show_reasoning)."),
        "tool_progress_command": F(False, "enable /verbose command in messaging gateway"),
        "tool_preview_length": F(0, "display.tool_progress_overrides is deprecated (use display.platforms); a user-set value is still honored at runtime and folded into platforms by migration. max chars for tool call previews (0 = no limit)"),
        "friendly_tool_labels": F(True, "Human-phrased status labels for built-in tools (\"Reading <file>\") in CLI spinner and gateway/desktop tool-progress; custom/plugin/MCP tools use the raw preview."),
        "turn_summary": F(True, "CLI-only post-turn line: \"⋯ 12.4s · edited 2 files +18 -3 · read 4 files · ran 3 commands\". Never in quiet/non-interactive or gateway surfaces (own footer)."),
        "spinner_token_flow": F(True, "CLI-only: cumulative turn output tokens on the live spinner (\"· ↓ 1.2k tok\")."),
        "tool_progress_grouping": F("accumulate", "Gateway tool-progress grouping where edits are supported: \"accumulate\" edits one bubble | \"separate\" one message per tool (noisier). Needs tool_progress enabled. Per-platform: display.platforms.<platform>.tool_progress_grouping."),
        "status_phrases": F({}, "Custom long-running status phrases. Defaults: gateway/assets/status_phrases.yaml. `path`/`paths` = HERMES_HOME-relative YAML files/dirs (or conventional status_phrases.yaml / status_phrases/*.yaml). Keys: status, generic. mode: \"append\" (default) | \"replace\". Per-platform: display.platforms.<platform>.status_phrases."),
        "reasoning_style": F("code", "Reasoning summary rendering: \"code\" (💭 fenced block) | \"blockquote\" (\"> \") | \"subtext\" (\"-# \" Discord small grey text; Discord's default). Per-platform via display.platforms.<platform>.reasoning_style."),
        "ephemeral_system_ttl": F(0, "Auto-delete EphemeralReply system notices (\"✨ New session started!\", …) after N seconds where deletion is supported (Telegram; others ignore). Agent responses are never touched. 0 = disabled."),
        # Per-platform display/streaming overrides; unset keys fall through to the global.
        # Telegram has smooth native draft streaming (on); Discord/Slack only edit-based
        # streaming, which flickers (off). Gap-fillers only: explicit user values win, and the
        # global streaming.enabled master switch still gates everything.
        "platforms": {
            "telegram": {
                "streaming": F(True),
            },
            "discord": {
                "streaming": F(False),
            },
            "slack": {
                "streaming": F(False),
            },
        },
        # Gateway runtime footer on the FINAL message, e.g. `model · 68% · ~/projects/hermes`.
        # Per-platform: display.platforms.<platform>.runtime_footer.
        "runtime_footer": {
            "enabled": F(False),
            "fields": F(["model", "context_pct", "cwd"], "order shown; drop any to hide. Opt-in extras: latency, served_model (alias → the deployment a routing proxy reported / Hermes' fallback route)."),
        },
        # CLI/TUI status bar fields. Non-empty = only listed fields show (built-in order kept,
        # config controls visibility not ordering); empty = default set. Available: model,
        # context_detail, context_pct, cache_hit, latency, tps, compressions, bg_tasks,
        # bg_processes, bg_subagents, goal, git_branch (⎇ current branch, opt-in only),
        # duration, prompt_elapsed, idle_since, focus, yolo, stash, battery, title, total_tokens
        # (session Σ, opt-in only). Narrow terminals still drop
        # context_detail/prompt_elapsed/idle_since.
        "status_bar": {
            "fields": F([]),
        },
        # Petdex animated mascot (github.com/crafter-station/petdex): cosmetic sprite across
        # CLI/TUI/desktop, managed with `hermes pets`. No effect on prompt caching.
        "pet": {
            "enabled": F(False),
            "slug": F("", "active pet slug in get_hermes_home()/pets/; empty → first installed"),
            "render_mode": F("auto", "auto (detect kitty/iTerm2/sixel, else unicode half-blocks) | kitty | iterm | sixel | unicode | off"),
            "scale": F(0.33, "Size scalar relative to native 192×208 frames, shared by desktop canvas and CLI/TUI column width. Half-block fallback clamps to a legibility floor."),
            "unicode_cols": F(0, "Hard override for terminal column width; 0 = derive from scale."),
        },
    },
    # gateway/webapp_listener.py
    "webapp": {
        "enabled": F(False),
        "host": F("127.0.0.1"),
        "port": F(9120),
        "public_url": F(""),
    },
    "dashboard": {
        "theme": F("default", "Visual theme: \"default\" | \"midnight\" | \"ember\" | \"mono\" | \"cyberpunk\" | \"rose\""),
        "turn_isolation": F(False, "Process-isolation rollout controls. Read via the raw config loader, so tui_gateway.server also owns explicit defaults."),
        "compute_host_heartbeat_secs": F(15),
        "compute_host_respawn_max": F(3),
        "show_token_analytics": F(False, "Token/cost analytics surfaces are hidden by default: the numbers are a local LOWER-BOUND estimate, not billing — only successful main-agent responses with a response.usage count; auxiliary calls, retries, fallbacks and cache writes are missed, so the total can be 10x-100x under the provider bill."),
        "trusted_proxies": F([], "IPs / bounded CIDRs of reverse proxies trusted to supply X-Forwarded-Proto/-For. Loopback always trusted; wildcards and /0 rejected (spoofing guard)."),
        "ws_ping_interval": F(20.0, "WS keepalive (s), NON-loopback binds only (loopback never pings); fail after TWO missed pongs under the ~100 s tunnel cap (web_server_keepalive). Remote: 60/40. null or 0 = pings off.", nullable=True),
        "ws_ping_timeout": F(20.0),
        "ws_orphan_reap_grace_s": F(20.0, "Grace (seconds) before a WS-orphaned gateway session is interrupted/reaped after its client disconnects. 0 = park forever. Env: HERMES_TUI_WS_ORPHAN_REAP_GRACE_S."),
        "ws_orphan_activity_stale_s": F(600.0, "A detached RUNNING turn is only interrupted once its activity clock (API waits, stream tokens, tool heartbeats) has been idle this many seconds; an active turn runs to completion. Default = agent.turn_liveness.timeout_s. 0 = interrupt at grace."),
        "startup_orphan_sweep": F(True, "On gateway boot, close tui/desktop/subagent rows orphaned by a dead gateway (start AND newest message older than HERMES_TUI_SESSION_TTL_S, default 6h) with end_reason='startup_orphan_reap'; otherwise they stay phantom \"active\" forever. Messaging-gateway and live sessions are never touched; swept rows stay resumable. The ws-orphan grace timer above is in-process, so a gateway restart (update, crash, systemd) leaves disconnected sessions ``ended_at IS NULL`` forever — phantom \"active\" rows in /resume and dashboards."),
        # OAuth gate (engaged when --host is set and --insecure is not), read by the Nous Portal
        # plugin. Env HERMES_DASHBOARD_OAUTH_CLIENT_ID / HERMES_DASHBOARD_PORTAL_URL win when
        # non-empty. Empty client_id = no provider; empty portal_url = production.
        "oauth": {
            "client_id": F("", "agent:{instance_id} — Portal provisions this"),
            "portal_url": F(""),
        },
        # Username/password gate (dashboard_auth/basic plugin, no OAuth IDP). Active when
        # username plus password_hash (preferred) or password (hashed in-memory) are set; empty
        # username = no-op. Env HERMES_DASHBOARD_BASIC_AUTH_USERNAME / _PASSWORD_HASH /
        # _PASSWORD / _SECRET / _TTL_SECONDS win when non-empty. secret signs session tokens;
        # empty = random per-process key (sessions die on restart, no multi-worker) — set 32+
        # random bytes. Hash: plugins.dashboard_auth.basic.hash_password('PW').
        "basic_auth": {
            "username": F(""),
            "password_hash": F("", "scrypt$..."),
            "password": F("", kind=Kind.TEXT, secret=True),
            "secret": F("", kind=Kind.TEXT, secret=True),
            "session_ttl_seconds": F(0, "0 → plugin default (12h)"),
        },
        # session_token plugin: a provisioned HERMES_DASHBOARD_SESSION_TOKEN (literal or
        # file:<path>) authorizes the gated dashboard; enabled: false opts out
        "session_token_auth": {
            "enabled": F(True),
        },
        # Drain-control token auth (dashboard_auth/drain plugin): the secret is NOT here (env
        # HERMES_DASHBOARD_DRAIN_SECRET); no-op unless >=256-bit, weak secrets rejected
        # (fail-closed).
        "drain_auth": {
            "scope": F("drain"),
            "min_secret_chars": F(43),
        },
        "public_url": F("", "Public URL (env HERMES_DASHBOARD_PUBLIC_URL): full authority (scheme + host + optional prefix, e.g. https://example.com/hermes) for the OAuth redirect_uri; its hostname is trusted by Host/Origin guards and engages the auth gate when non-loopback. For proxies that don't forward X-Forwarded-Host/-Proto/-Prefix; X-Forwarded-Prefix is then IGNORED on the OAuth path. Empty or malformed (no http(s):// + host, or quote/angle/whitespace chars) = reconstruct from headers."),
    },
    "privacy": {
        "redact_pii": F(False, "hash user IDs and strip phone numbers from LLM context"),
    },
    # Text-to-speech. Each provider accepts an optional `max_text_length:` override for the
    # per-request input-character cap; omit to use the provider's documented limit (OpenAI 4096,
    # xAI 15000, MiniMax 10000, ElevenLabs 5k-40k model-aware, Gemini 32000, Edge 5000, Mistral
    # 4000, NeuTTS/KittenTTS 2000).
    "tts": {
        "provider": F("edge", "\"edge\" (free) | \"elevenlabs\" (premium) | \"openai\" | \"xai\" | \"minimax\" | \"mistral\" | \"gemini\" | \"deepinfra\" | \"neutts\" (local) | \"kittentts\" (local) | \"piper\" (local)", kind=Kind.TEXT),
        "keep_warm_seconds": F(60, "Seconds a local engine (Piper, KittenTTS) stays loaded after the last speech toggle turns off, so a quick re-activation (wake word, voice-chat restart) skips the reload. 0 unloads immediately."),
        "streaming": {
            "min_len": F(20, "Shortest first sentence (chars) spoken on its own by streaming TTS; shorter openers ride with the next sentence. 20 suits English; CJK voice setups use ~6."),
        },
        "edge": {
            "voice": F("en-US-AriaNeural", "Popular: AriaNeural, JennyNeural, AndrewNeural, BrianNeural, SoniaNeural"),
        },
        "elevenlabs": {
            "voice_id": F("pNInz6obpgDQGcFmaJgB", "Adam"),
            "model_id": F("eleven_multilingual_v2"),
        },
        "openai": {
            "model": F("gpt-4o-mini-tts", kind=Kind.TEXT),
            "voice": F("alloy", "gpt-4o-mini-tts voices: alloy, ash, ballad, cedar, coral, echo, fable, marin, nova, onyx, sage, shimmer, verse"),
            "consent_attestation": F("", "Forwarded verbatim in the request body for OpenAI-compatible servers whose cloned voices demand it (400 consent_required otherwise); \"\" sends nothing."),
            "pcm_sample_rate": F(24000, "Raw PCM rate for streaming playback. OpenAI emits 24 kHz; a compatible endpoint that reports its rate (X-Audio-Sample-Rate header) overrides this automatically."),
        },
        "gemini": {
            "model": F("gemini-2.5-flash-preview-tts", kind=Kind.TEXT),
            "voice": F("Kore"),
            "audio_tags": F(False, "Gemini 3.1: aux-model rewrite inserts [audio tags] into the TTS script only."),
            "persona_prompt_file": F("", "Optional local text file with performance direction; may include a `{transcript}` placeholder, else the live transcript is appended."),
        },
        "xai": {
            "voice_id": F("eve", "or a custom voice ID (docs.x.ai custom voices)"),
            "language": F("en", "BCP-47 code (\"en\", \"pt-BR\") or \"auto\""),
            "speed": F(1.0, "0.7–1.5"),
            "auto_speech_tags": F(False, "insert expressive audio tags via LLM rewrite"),
            "optimize_streaming_latency": F(0, "0–2, trades quality for lower latency"),
            "sample_rate": F(24000, "22050 / 24000 / 44100 / 48000"),
            "bit_rate": F(128000, "MP3 bitrate; only applies when codec=mp3"),
        },
        "mistral": {
            "model": F("voxtral-mini-tts-2603", kind=Kind.TEXT),
            "voice_id": F("c69964a6-ab8b-4f8a-9465-ec0925096ec8", "Paul - Neutral"),
        },
        "minimax": {
            "model": F("speech-02-hd", kind=Kind.TEXT),
            "voice_id": F("English_expressive_narrator"),
        },
        "kittentts": {
            "model": F("KittenML/kitten-tts-nano-0.8-int8", "nano 25MB; micro 41MB; mini 80MB", kind=Kind.TEXT),
            "voice": F("Jasper"),
        },
        "neutts": {
            "ref_audio": F("", "path to reference voice audio (empty = bundled default)"),
            "ref_text": F("", "path to reference voice transcript (empty = bundled default)"),
            "model": F("neuphonic/neutts-air-q4-gguf", "HuggingFace model repo", kind=Kind.TEXT),
            "device": F("cpu", "cpu, cuda, or mps"),
        },
        "piper": {
            "voice": F("en_US-lessac-medium", "Voice name (downloaded on first use) or absolute path to a .onnx file; list: github.com/OHF-Voice/piper1-gpl/blob/main/docs/VOICES.md. Optional keys: voices_dir (~/.hermes/cache/piper-voices/), use_cuda, length_scale (2.0 = twice as slow), noise_scale, noise_w_scale, volume, normalize_audio."),
        },
        "deepinfra": {
            "model": F("", "empty = first tts-tagged model from the live catalog", kind=Kind.TEXT),
            "voice": F("default"),
        },
    },
    "stt": {
        "enabled": F(True),
        "echo_transcripts": F(True, "Echo the raw transcript of gateway voice messages back as a 🎙️ message."),
        "language": F("en", "No seeded \"provider\" (a stored value is an explicit pick; unset = autodetect): local | groq | openai | mistral | elevenlabs | deepinfra | xai. Global language hint unless a per-provider one overrides it; \"en\" because Whisper auto-detect misreads short clips; \"\" = auto; \"es\", ..."),
        "streaming": F(False, "live partial text while speaking (openai/xai/elevenlabs); failure = file path"),
        "cloud_trim_silence": F(True, "Pre-upload ffmpeg silence trim (local whisper uses VAD); failure = raw upload."),
        "cloud_trim_threshold_db": F(-40, "quieter than this counts as silence"),
        "cloud_trim_keep_ms": F(300, "how much of each pause survives (natural pacing)"),
        "local": {
            "model": F("base", "tiny, base, small, medium, large-v3, turbo", kind=Kind.TEXT),
            "language": F("", "blank = inherit stt.language; set \"en\", \"es\", ... to force"),
            "initial_prompt": F(""),
            "vad": F(True, "Anti-hallucination (faster-whisper decodes junk from silence). vad: Silero filter (false = raw audio, for music/ambient). A segment is dropped only if no_speech_prob ABOVE no_speech_prob_threshold AND avg_logprob BELOW logprob_threshold."),
            "vad_min_silence_ms": F(500, "min silence (ms) that splits speech chunks"),
            "no_speech_prob_threshold": F(0.6),
            "logprob_threshold": F(-1.0),
            "unload_after_idle_seconds": F(0, "0 = never; e.g. 300 frees the model after 5min"),
        },
        "groq": {
            "model": F("whisper-large-v3-turbo", "whisper-large-v3-turbo, whisper-large-v3", kind=Kind.TEXT),
            "language": F("", "blank = inherit stt.language; set \"en\", \"es\", ... to force"),
        },
        "openai": {
            "model": F("whisper-1", "whisper-1, gpt-4o-mini-transcribe, gpt-4o-transcribe, gpt-transcribe", kind=Kind.TEXT),
            "streaming_model": F("gpt-live-transcribe", "stt.streaming; the one model with mid-utterance deltas"),
            "language": F("", "blank = inherit stt.language; set \"en\", \"es\", ... to force"),
            "timeout": F(60, "seconds; allow self-hosted backends time to cold-start"),
            "max_retries": F(1, "OpenAI SDK transport retries"),
        },
        "mistral": {
            "model": F("voxtral-mini-latest", "voxtral-mini-latest, voxtral-mini-2602", kind=Kind.TEXT),
            "language": F("", "blank = inherit stt.language; set \"en\", \"es\", ... to force"),
        },
        "xai": {
            "model": F("", "\"\" = STT_XAI_MODEL or grok-voice-transcribe-2.0; or grok-voice-transcribe-1.0", kind=Kind.TEXT),
            "language": F("", "blank = inherit stt.language; set \"en\", \"es\", ... to force"),
        },
        "elevenlabs": {
            "model_id": F("scribe_v2", "scribe_v2, scribe_v1"),
            "language_code": F("", "blank = inherit stt.language; set \"eng\", \"spa\", ... to force"),
            "tag_audio_events": F(False),
            "diarize": F(False),
        },
        "deepinfra": {
            "model": F("", "empty = first stt-tagged model from the live catalog", kind=Kind.TEXT),
        },
    },
    "voice": {
        "voice_chat_mode": F("chained", "How the Desktop voice conversation is wired: chained — STT → Hermes turn → TTS (the stt.* / tts.* providers below) gpt-live — one full-duplex voice model (OpenAI GPT-Live) owns the mic and speaker and DELEGATES every real request to Hermes (any model / provider you have selected); needs an OpenAI API key. $0.05/min voice layer billing."),
        "gpt_live": {
            "model": F("gpt-live-1", kind=Kind.TEXT),
            "voice": F("marin", "marin | quartz | ripple | vesper | willow | stone | gleam | meridian | ..."),
            "instructions": F("", "Extra sentences appended to the live model's conversation persona (tone, pacing, language)."),
        },
        "record_key": F("ctrl+b"),
        "submit_mode": F("direct", "TUI: direct submits immediately; draft = editable transcript"),
        "max_recording_seconds": F(120),
        "auto_tts": F(False),
        "auto_tts_mode": F("all", "all (legacy) | voice_only (audio only after voice input)"),
        "client_direct": F(True, "Desktop remote clients call STT/TTS providers DIRECTLY (config + key fetched over authenticated REST at session start) instead of relaying via the gateway."),
        "beep_enabled": F(True, "record start/stop beeps in CLI voice mode"),
        "beep_volume": F(0.3, "beep amplitude multiplier, 0.0-1.0"),
        "thinking_sound": F(True, "ambient bubble sound while the agent works (volume = beep_volume)"),
        "silence_threshold": F(200, "RMS below this = silence (0-32767)"),
        "silence_duration": F(3.0, "seconds of silence before auto-stop"),
        "barge_in": F(True, "interrupt the agent / stop TTS when the user starts talking"),
        "barge_in_grace_seconds": F(0.5, "Trip suppression after TTS onset (mic stays live the whole turn)."),
        "barge_in_threshold_multiplier": F(3.0, "Speech trigger = quiet-room floor x this (floor calibrated BEFORE playback)."),
        "stop_phrases": F(["stop"], "Saying EXACTLY one of these (case-insensitive, punctuation ignored) ends the voice chat instead of going to the agent. [] disables."),
    },
    # Native images (vision_analyze, browser screenshots, replayed user images) are re-sent on
    # every later call.
    "vision": {
        "embed_target_bytes": F(262144, "Byte budget for one embedded image (clamped 64 KiB..4 MiB). Raise it for dense phone screenshots of tables the model calls \"unreadable\" at 256 KB."),
        "max_calls_per_image": F(None, "How often vision_analyze may embed the SAME image (region crops included) per session. null = 3 inside delegated subagents (they run unattended), unlimited for the main agent; an explicit number applies everywhere; 0 = unlimited.", kind=Kind.INT),
        "replay_recent_images": F(3, "newest user images re-sent on turns rebuilt from state.db; 0 = off"),
    },
    # "Hey Hermes" hands-free wake word: always-on, on-device hotword detection that starts a
    # fresh voice session. Off by default; toggle with /wake.
    "wake_word": {
        "enabled": F(False),
        "surface": F("auto", "eligible surface: \"auto\" (first claimant) | \"cli\" | \"tui\" | \"gui\""),
        "input_device": F(None, "PortAudio input device index/name; null = process default"),
        "capture": F("auto", "auto | local | client (desktop streams mic via wake.feed)"),
        "provider": F("auto", "auto: first platform-supported engine (openwakeword, sherpa, porcupine). Explicit choices stay pinned. Porcupine needs PORCUPINE_ACCESS_KEY.", kind=Kind.TEXT),
        "phrase": F("hey hermes", "sherpa: this IS the detected phrase; other engines: cosmetic label (detection is keyed by the model/keyword below)"),
        "sensitivity": F(0.6, "0.0-1.0 threshold, consistent across engines (higher = stricter)"),
        "confirmation_frames": F(3, "openWakeWord/pyopen-wakeword only: consecutive over-threshold frames to fire (higher = fewer false triggers, more latency; 1 = single-frame)"),
        "start_new_session": F(True, "fresh session on wake vs. continue the current one (detached-spawn: ok — a config key)"),
        "profile_routing": F(True, "sherpa only: listen for every wake-enabled profile's phrase and route to it"),
        "openwakeword": {
            "model": F("hey_hermes", "\"hey_hermes\" | built-in openWakeWord name (\"hey_jarvis\", \"alexa\", ...) | path to a custom .tflite model", kind=Kind.TEXT),
        },
        "sherpa": {
            "model_dir": F("", "sherpa-onnx KWS model dir; empty = auto-download the small English zipformer"),
        },
        "porcupine": {
            "keyword": F("jarvis", "built-in keyword (\"jarvis\", \"computer\", ...) or path to a custom .ppn"),
        },
    },
    "human_delay": {
        "mode": F("off"),
        "min_ms": F(800),
        "max_ms": F(2500),
    },
    # Context engine — how the context window is managed near the token limit. "compressor" =
    # built-in lossy summarization; or a plugin name (e.g. "lcm") installed in
    # plugins/context_engine/<name>/ or ~/.hermes/plugins/.
    "context": {
        "engine": F("compressor"),
        # Return freed glibc pages at agent/TUI cleanup boundaries (no-op elsewhere).
        "memory_trim": {
            "enabled": F(True),
            "cooldown_seconds": F(60.0),
            "log_every_n": F(1, "INFO-log every Nth periodic trim; force paths always log."),
            "info_log_min_delta_mb": F(0.0, "Suppress INFO logs when the readable RSS delta is smaller; 0 = log all."),
        },
    },
    # Persistent memory — bounded curated memory injected into the system prompt
    "memory": {
        "memory_enabled": F(True),
        "user_profile_enabled": F(True),
        "prefetch_spill_enabled": F(False, "External recall opt-in to hooks.output_spill."),
        "write_approval": F(False, "Approval gate for memory writes on BOTH foreground turns and the background review fork. true = foreground writes prompt inline; background writes are staged (/memory pending|approve <id>|reject <id>). To disable memory: memory_enabled."),
        "memory_char_limit": F(2200, "~800 tokens at 2.75 chars/token"),
        "user_char_limit": F(1375, "~500 tokens at 2.75 chars/token"),
        "nudge_interval": F(10, "Periodic built-in memory review; 0 when an external provider auto-extracts."),
        "provider": F("", "One catalog-installed external provider (honcho, hindsight, supermemory, mem0, openviking, holographic). Empty = built-in only.", kind=Kind.TEXT),
    },
    # Subagent delegation: `backend` = task-routing strategy ("default": keys below),
    # `backends.<name>` = its settings.
    "delegation": {
        "backend": F("default"),
        "backends": F({}),
        "model": F("", "e.g. \"google/gemini-3-flash-preview\" (empty = inherit parent)", kind=Kind.TEXT),
        "provider": F("", "e.g. \"openrouter\" (empty = inherit parent provider + credentials)", kind=Kind.TEXT),
        "fallback_providers": F(None, "Fallback chain for delegated children (same entry format as the top-level list). For an unpinned child, null = inherit the parent chain; [] = disable fallback. A child pinned by provider, endpoint, or model gets no fallback unless this setting declares one explicitly."),
        "base_url": F("", "direct OpenAI-compatible endpoint for subagents", kind=Kind.TEXT),
        "api_key": F("", "key for delegation.base_url (empty = the parent's key, or the named provider's own)", kind=Kind.TEXT, secret=True),
        "api_mode": F("", "Wire protocol for delegation.base_url: \"chat_completions\" | \"codex_responses\" | \"anthropic_messages\". Empty = auto-detect from URL (e.g. /anthropic suffix); set explicitly for non-standard endpoints.", kind=Kind.TEXT),
        "request_overrides": F({}, "Per-child request settings on every delegation call (all resolution branches). Top-level keys = API kwargs (e.g. service_tier); \"extra_body\" sub-dict merges into extra_body, e.g. {\"extra_body\": {\"provider\": {\"sort\": \"throughput\"}}}. Explicit values win OVER runtime/parent overrides (extra_body deep-merged 1 level)."),
        "compression_threshold_tokens": F(0, "compression_threshold_tokens: optional absolute cap on a subagent's compaction TRIGGER (not the request payload), applied as the lower of this and the child's ratio threshold. 0 (default) = no subagent-specific cap; children compact where the parent does — the lower of 0.50 x window and the global compression.threshold_tokens cap. A replay of a 1,393-agent run showed 200K-400K caps within 5% of each other in cost once cache prefixes are intact, and every compaction is a chance to lose detail, so the default stays off. A token count >= 16000 enables it; other values (true, \"200k\") are config errors: warned and ignored."),
        "inherit_mcp_toolsets": F(True, "Narrowed child toolsets keep the parent's MCP toolsets (toolsets=[\"web\"] keeps MCP); false = strict"),
        "max_iterations": F(None, "Per-child iteration cap, parsed like agent.max_turns: None = unlimited (250 truncated work), int caps."),
        "max_summary_chars": F(24000, "Hard per-summary char ceiling on subagent results, layered on the dynamic budget (each summary is sized to the parent's remaining context headroom; trimmed text spills to ~/.hermes/cache/delegation/ with a head+tail window + read_file offset footer, nothing lost). 0 disables the ceiling; the dynamic budget still applies."),
        "child_timeout_seconds": F(0, "Inactivity cap per child (seconds, floor 30) — time with NO progress, not total runtime. 0 = no cap: children fail only from real errors (API, tools, iteration budget). A progressing child (including one waiting on a multi-minute completion) restarts the window; a frozen one is caught."),
        "reasoning_effort": F("", "Subagent effort: \"ultra\" | \"max\" | \"xhigh\" | \"high\" | \"medium\" | \"low\" | \"minimal\" | \"none\" (empty = inherit)"),
        "max_concurrent_children": F(10, "Max parallel children per batch AND concurrent background units (async beyond it runs sync). Floor 1."),
        "prefix_stagger_seconds": F(0, "max s siblings wait for the 1st child's 1st chunk (not a stagger); 0 = off"),
        "independent_completions": F(False, "Background fan-outs return as ONE message when the whole call finishes. true = each task (or `group`) returns on its own as it finishes — more new turns for the orchestrator."),
        "gateway_mode": F("auto", "gateway: inline (join in the turn) | background | auto = inline where interim msgs are off"),
        "max_spawn_depth": F(1, "Orchestrator role controls. Depth floored at 1, no ceiling; each level multiplies cost. 1 = flat, 2 = orchestrator→leaf, 3+ = deeper"),
        "orchestrator_enabled": F(True, "false = every child is a leaf, whatever max_spawn_depth says"),
        "oneshot_max_children": F(2, "Total subagents a finite one-shot run (hermes chat -q / --oneshot) may spawn; 0 = unlimited. Each child re-pays a cold system prompt and re-explores the repo, and one-shot spawns are mostly \"review my own work\" rather than parallel work (agent/oneshot_footprint.py)."),
        "subagent_auto_approve": F(False, "Subagent threads ALWAYS resolve approvals non-interactively (the parent TUI owns stdin; input() from a worker would deadlock). false = auto-deny, true = auto-approve \"once\"; both log a warning audit line. true only for trusted batch work."),
        "surface_child_process_notifications": F(False, "Subagent background processes (task_id \"sa-...\") route notify_on_complete / watch_pattern notifications to the PARENT; false suppresses them (the child's result is the deliverable). Async-delegation results are NEVER suppressed. auto_resume: opt-in (spends tokens unattended), gives up with one failure after the deadline."),
        "resumable_ttl_hours": F(48),
        "max_resumable": F(32),
        "auto_resume": F(False),
        "auto_resume_deadline_minutes": F(360),
    },
    "prefill_messages_file": F("", "Ephemeral prefill messages file — JSON list of {role, content} dicts injected at the start of every API call for few-shot priming. Never saved to sessions/logs/trajectories."),
    # Goals — persistent cross-turn /goal loop: after each turn an aux-model judge checks if the
    # goal is satisfied, else a continuation prompt re-enters the session until done, budget
    # exhausted, or paused. Judge failures fail OPEN; the budget is the backstop.
    "goals": {
        "max_turns": F(20, "Max continuation turns before auto-pause (/goal resume) — guards against judge false negatives and unbounded spend."),
    },
    # Loops — /loop re-runs a prompt or slash command on a cadence in-session. Fixed interval
    # fires on the user's clock; self-paced (no interval) starts at the floor and backs off
    # exponentially while replies stop changing.
    "loops": {
        "min_interval_seconds": F(30, "smallest fixed interval; tighter cadences raised to it"),
        "max_ticks": F(100, "auto-pause after this many wakeups unless --times set; 0 = unlimited"),
        "self_paced_floor_seconds": F(60, "Self-paced cadence bounds (seconds)."),
        "self_paced_ceiling_seconds": F(900),
    },
    # Mixture of Agents — named presets used by /moa. A preset is an execution mode around the
    # main model, not a model itself: references + aggregator synthesize private guidance before
    # each main-model iteration.
    "moa": {
        "default_preset": F("default"),
        "active_preset": F(""),
        "save_traces": F(False, "Write each MoA turn (reference + aggregator exact input/output/usage) as JSONL to <hermes_home>/moa-traces/<session_id>.jsonl (or trace_dir) for auditing."),
        "trace_dir": F(""),
        "privacy_filter": F("", "PII/credential redaction of advisor outputs: \"\" off | \"display\" (UI reference blocks + traces only; aggregator sees raw) | \"full\" (also the aggregator prompt). Advisors can echo PII from the conversation (emails, formatted phone numbers) and credential shapes into reference blocks, traces, and the aggregator prompt. Modes ('' = off, the default): \"display\" — redact user-visible surfaces only (reference blocks shown in the UI + saved MoA trace records); the aggregator still sees raw advisor text. \"full\" — additionally redact the advisor text injected into the aggregator prompt (issue)."),
        "presets": {
            "default": {
                "reference_models": F([{"provider": "openai-codex", "model": "gpt-6.1-sol"}, {"provider": "openrouter", "model": "deepseek/deepseek-v4-pro"}]),
                "aggregator": {
                    "provider": F("openrouter", kind=Kind.TEXT),
                    "model": F("anthropic/claude-opus-4.8", kind=Kind.TEXT),
                },
                "enabled": F(True),
            },
        },
    },
    # Skills — external skill directories shared across tools/agents. Paths are expanded (~,
    # ${VAR}) and resolved; read-only — creation goes to ~/.hermes/skills/ unless create_dir
    # redirects it.
    "skills": {
        "external_dirs": F([], "e.g. [\"~/.agents/skills\", \"/shared/team-skills\"]"),
        "index_desc_limit": F(60, "skill-index description chars (60..1024); wider routes better, costs tokens"),
        "create_dir": F("", "Where skill_manage-created skills go (empty = profile-local dir). When set, new skills land here AND agent-facing instructions name this path; expanded (~, ${VAR}), relative to HERMES_HOME."),
        "project_discovery": F(True, "In a git checkout, <root>/.hermes/skills/ and <root>/.agents/skills/ load as the highest-precedence tier — ONLY if the root is in trusted_project_dirs. false = no scan, no untrusted-skills notice."),
        "trusted_project_dirs": F([], "Trusted project roots; managed by `hermes skills trust` / `untrust`."),
        "auto_load": F([], "Skill names pinned as fully loaded in every new session (CLI, TUI, gateway, cron, API). Resolved once when the agent's prompt is first built; missing/disabled names warn and skip; HERMES_IGNORE_RULES suppresses the list like the other auto-injected context."),
        "template_vars": F(True, "Substitute ${HERMES_SKILL_DIR} / ${HERMES_SESSION_ID} in SKILL.md content."),
        "inline_shell": F(False, "Pre-execute !`cmd` snippets in SKILL.md, inlining stdout (dates, git state...). Off: host-unapproved skill-author code; community hub installs never auto-execute."),
        "inline_shell_timeout": F(10, "seconds per !`cmd` snippet"),
        "guard_agent_created": F(False, "Security-scan skills the agent writes via skill_manage. Off: the agent can run the same code via terminal() ungated, so it mostly blocks prose with risky keywords. On: a dangerous verdict is a tool error the agent can retry. Hub installs are always scanned."),
        "tier1_advisory": F(True, "Advisory NVIDIA SkillEvaluator Tier 1 scan on `hermes skills install` (alongside the enforcing built-in guard), only if `skillevaluator` is on PATH (uv tool install \"skillevaluator @ git+https://github.com/NVIDIA/SkillEvaluator.git\"). Informational, never blocking; secrets-class findings shown red. No-op without it."),
        "write_approval": F(False, "Approval gate for skill_manage mutations on BOTH foreground turns and the background review fork. true = ALWAYS stage (SKILL.md too large for an inline prompt): /skills pending, /skills diff <id>, /skills approve|reject <id>."),
        "ledger": F(True, "Audit ledger: every skill mutation appends to ~/.hermes/skills/.curator_ledger.jsonl with before/after hashes (blobs under ~/.hermes/.curator_backups/blobs/); powers `hermes curator ledger` / `rollback <entry-id>`. Never a gate — failures can't block."),
        "ledger_max_bytes": F(5242880, "Size cap for that ledger: once the file grows past this, the next append rewrites it through the unchanged-file dedup and, if still over, drops the oldest entries (0 = keep the ledger append-only forever, the previous behaviour)."),
    },
    # Curator — background maintenance of AGENT-CREATED skills (never hub-installed): marks
    # long-unused skills stale, archives (never deletes) obsolete ones, optionally consolidates
    # overlaps via a forked aux-model agent. Inactivity-triggered from session start, no cron
    # daemon. `hermes curator status` shows the last run.
    "curator": {
        "enabled": F(True),
        "interval_hours": F(168, "hours between runs"),
        "min_idle_hours": F(2, "only run after the agent has been idle this long"),
        "stale_after_days": F(14, "mark \"stale\" after this many unused days"),
        "archive_after_days": F(30, "move to skills/.archive/ (recoverable) after this many"),
        "consolidate": F(False, "LLM consolidation (umbrella-building) pass. OFF = deterministic inactivity prune only, no aux-model cost. `hermes curator run --consolidate` overrides once."),
        "prune_builtins": F(False, "Also prune bundled built-ins (a suppression list stops `hermes update` restoring them); hub-installed skills are NEVER pruned. OFF by default: shipped skills vanishing from `skills_list` because nobody loaded them for 30 days surprised people (57 gone in one startup tick). true = built-ins age out like agent-created skills."),
        "archive_ttl_days": F(0, "TTL purge of skills/.archive/: 0 = never; > 0 lets the explicit `hermes curator purge` delete older archived skills (never automatic; logged in the ledger)."),
        # Before a consolidation pass (the only one that rewrites skill content in place),
        # snapshot ~/.hermes/skills/ to
        # ~/.hermes/skills/.curator_backups/<utc-iso>/skills.tar.gz (`hermes curator rollback`).
        # The prune-only pass just moves directories into .archive/ and takes none.
        "backup": {
            "enabled": F(True),
            "keep": F(2, "retain last N regular snapshots"),
        },
    },
    "timezone": F("", "IANA timezone (e.g. \"Asia/Kolkata\", \"America/New_York\"). Empty = server-local time."),
    "slack": {
        "require_mention": F(True, "require @mention to respond in channels"),
        "free_response_channels": F("", "comma-separated channel IDs answered without mention"),
        "allowed_channels": F("", "if set, ONLY respond in these channel IDs (whitelist)"),
        "require_mention_channels": F("", "channel IDs where @mention is ALWAYS required"),
        "ignore_other_user_mentions": F(False, "Ignore messages whose first token @mentions another user unless the bot is also mentioned. Env: SLACK_IGNORE_OTHER_USER_MENTIONS."),
        "thread_require_mention": F(False, "require @mention in thread replies too"),
        "channel_prompts": F({}, "per-channel ephemeral system prompts"),
    },
    "discord": {
        "require_mention": F(True, "require @mention to respond in server channels"),
        "free_response_channels": F("", "comma-separated channel IDs answered without mention"),
        "allowed_channels": F("", "if set, ONLY respond in these channel IDs (whitelist)"),
        "auto_thread": F(True, "auto-create threads on @mention in channels (like Slack)"),
        "free_response_auto_thread": F(False, "Free-response channels reply inline by default; true also gives each top-level message in them its own thread (still mention-free). Env: DISCORD_FREE_RESPONSE_AUTO_THREAD."),
        "thread_require_mention": F(False, "require @mention in threads too (multi-bot threads)"),
        "bots_require_inline_mention": F(True, "Bot authors must type @thisbot to trigger a reply; Discord reply pings alone do not count. Set False only for trusted legacy relays. Humans are unaffected."),
        "history_backfill": F(True, "Prepend recent channel scrollback when triggered (recovers messages gated out by require_mention); limit = max messages scanned."),
        "history_backfill_limit": F(50),
        # Replay messages missed while offline, after reconnect/startup.
        "missed_message_backfill": {
            "enabled": F(False),
            "channels": F("", "comma-separated channel IDs; empty uses free_response_channels"),
            "window_seconds": F(21600, "only inspect messages from the last 6 hours"),
            "limit": F(100, "global cap on messages scanned per reconnect"),
            "max_dispatches": F(10, "cap on recovered messages dispatched per reconnect"),
            "max_attempts": F(3, "lifetime re-dispatch cap for one message, whatever its outcome"),
        },
        "reactions": F(True, "add 👀/✅/❌ reactions to messages during processing"),
        "websocket_liveness_interval_seconds": F(15, "Gateway transport health probe: inspects the WebSocket's ready/open/heartbeat state (never REST) as proof events still arrive. Any value 0 disables it."),
        "websocket_liveness_failure_threshold": F(2),
        "websocket_heartbeat_ack_max_age_seconds": F(60),
        "websocket_max_latency_seconds": F(30),
        "websocket_event_max_silence_seconds": F(14400, "Dispatch-side dimension: a socket that ACKs heartbeats but delivers no events for this long is treated as deaf. 4 h absorbs a quiet server overnight; 0 disables it."),
        "channel_prompts": F({}, "per-channel ephemeral system prompts (forum parents apply to child threads)"),
        "dm_role_auth_guild": F("", "Opt-in DM role auth: DISCORD_ALLOWED_ROLES normally authorizes guild messages only (DMs need DISCORD_ALLOWED_USERS). A guild ID here also authorizes DMs from that guild's members holding the allowed role. Unset / \"\" / 0 = off."),
        "server_actions": F("", "discord / discord_admin tools: allowed actions (comma string or YAML list; empty = all, subject to bot intents; unknown names dropped with a warning): list_guilds, server_info, list_channels, channel_info, list_roles, member_info, search_members, fetch_messages, list_pins, pin_message, unpin_message, create_thread, add_role, remove_role.", kind=Kind.ANY),
        "allow_any_attachment": F(False, "DEPRECATED no-op (uploads are always cached; messaging auth is the gate). Kept so existing configs don't error. Env: DISCORD_ALLOW_ANY_ATTACHMENT."),
        "max_attachment_bytes": F(33554432, "Max bytes per cached attachment (held in memory while written); 0 = no cap. Env: DISCORD_MAX_ATTACHMENT_BYTES."),
        "approval_mentions": F(False, "Mention allowed users on approval prompts so owners notice them in shared channels. Env: DISCORD_APPROVAL_MENTIONS."),
        "voice_channel_inactivity_timeout_seconds": F(300, "Voice-channel inactivity timeout (seconds); 0 = stay until `/voice leave`."),
        "voice_playback_timeout_seconds": F(120, "Minimum seconds before force-stopping a VC playback; the adapter probes clip duration and extends this floor so long TTS isn't cut off."),
        # Voice-channel software mixer (plugins/platforms/discord/voice_mixer.py): ambient
        # "thinking" bed, verbal acks and TTS OVERLAP (ambient ducked) vs stop-and-swap.
        "voice_fx": {
            "enabled": F(False, "master switch for the mixer subsystem"),
            "ambient_enabled": F(True, "play the idle \"thinking\" bed while tools run"),
            "ambient_path": F("", "custom loop audio file; \"\" = synthesised pad"),
            "ambient_gain": F(0.18, "idle bed loudness, 0.0–1.0"),
            "duck_gain": F(0.06, "ambient loudness while speech plays"),
            "speech_gain": F(1.0, "TTS / ack loudness, 0.0–1.0"),
            "ack_enabled": F(True, "speak a short phrase before the first tool call"),
            "ack_phrases": F(["Let me look into that.", "One moment.", "Checking on that now.", "Give me a sec.", "On it."], "picked at random; [] disables phrases"),
        },
    },
    "whatsapp": F({}),
    "telegram": {
        "reactions": F(False, "add 👀/✅/❌ reactions to messages during processing"),
        "channel_prompts": F({}, "per-chat/topic ephemeral system prompts (topics inherit from parent group)"),
        "allowed_chats": F("", "if set, ONLY respond in these group/supergroup chat IDs"),
        "extra": {
            "rich_messages": F(False, "Bot API 10.1 native rich messages (tables/task lists/math). Off = legacy MarkdownV2, since rich messages are hard to copy as plain text."),
            "rich_drafts": F(False, "rich_drafts (experimental): rich DM previews; off: Desktop/macOS overlays draft frames. plain: raw previews that only grow"),
            "plain_drafts": F(False, "rich_drafts (experimental): rich DM previews; off: Desktop/macOS overlays draft frames. plain: raw previews that only grow"),
            "allow_cjk_rich_messages": F(False, "CJK stays on legacy MarkdownV2 (Telegram Desktop/macOS garbles rich CJK,); set True on an unaffected client to get native rich tables for CJK."),
            "dm_topic_auto_transfer": F(False, "/topic mode: root-DM message opens a fresh topic"),
        },
    },
    "mattermost": {
        "require_mention": F(True, "require @mention to respond in channels"),
        "free_response_channels": F("", "comma-separated channel IDs answered without mention"),
        "allowed_channels": F("", "if set, ONLY respond in these channel IDs (whitelist)"),
        "channel_prompts": F({}, "per-channel ephemeral system prompts"),
    },
    "matrix": {
        "require_mention": F(True, "require @mention to respond in rooms"),
        "free_response_rooms": F("", "comma-separated room IDs answered without mention"),
        "allowed_rooms": F("", "if set, ONLY respond in these room IDs (whitelist)"),
    },
    # Approvals for dangerous commands. mode: manual (always prompt) | smart (aux LLM
    # auto-approves low-risk) | off (= --yolo) cron_mode / single_query_mode / unattended_mode:
    # deny | approve — what to do when a cron job, a -q session (HERMES_INTERACTIVE=1 but nobody
    # to answer), an unattended platform (webhook, msgraph_webhook, api_server) or a
    # Kanban/process/delegation wake turn hits one. deny blocks instantly (and, except a
    # person's own -q, refuses gh pr merge, gh api writes, a push to main) instead of waiting
    # out the timeout and failing closed. timeout: seconds before an unanswered prompt fails
    # closed (CLI and gateway). 60s proved too tight for Telegram/Discord push notifications,
    # hence 300.
    "approvals": {
        "mode": F("smart", "single_query_mode — what to do when a single-query (-q) session hits a dangerous command. -q runs export HERMES_INTERACTIVE=1 (for interactive sudo prompts) but have NO user waiting to answer approval prompts — an unanswered prompt just waits the full timeout then fails closed, so the agent is forced to work around the block (often via execute_code). This setting makes that intent explicit: deny — block the command and let the agent find another way (default, safe; mirrors cron_mode deny) approve — auto-approve all dangerous commands in single-query mode These surfaces bind a session platform like chat gateways do, but have no send_exec_approval and no /approve channel — a pending approval there just blocks for the full timeout with nobody to answer: deny — block the command instantly and let the agent find another way (default, safe; mirrors cron_mode deny) approve — auto-approve all dangerous commands on unattended platforms"),
        "timeout": F(300),
        "discord_prompt_timeout": F(300, "Discord buttons stay clickable (min 30 s, cap MAX_SAFE_TIMEOUT_S)"),
        "cron_mode": F("deny"),
        "single_query_mode": F("deny"),
        "unattended_mode": F("deny"),
        "smart_policy": F("", "Extra rules appended to the smart-approval guardian's SYSTEM prompt, e.g. \"Always ESCALATE commands touching /etc\"."),
        "denial_breaker_threshold": F(3, "After this many consecutive guardian DENYs in a session, the deny message escalates to a hard-stop (report to user / ask for /approve). Approval resets; 0 off."),
        "deny": F([], "Case-insensitive fnmatch globs against terminal commands; a match blocks even under --yolo / mode=off. Quote in YAML when starting with * or containing {}/!/: e.g. \"git push --force*\"."),
        "approvers": F(["*"], "Who may answer a chat approval/slash confirm/clarify: [\"*\"] any admitted member; [] requester + admins (+ ids)."),
        "approvers_only": F(False, "opt-in: exec approvals need a listed approver/admin, never just the requester (peer bot)"),
        "mcp_reload_confirm": F(True, "/reload mcp confirms before rebuilding the MCP tool set (it invalidates the prompt cache). \"Always Approve\" → false."),
        "destructive_slash_confirm": F(True, "/clear, /new, /reset, /undo confirm before discarding state (Approve Once / Always Approve / Cancel via approval.slash_confirm; native buttons on Telegram/Discord/Slack). \"Always Approve\" → false; HERMES_TUI_NO_CONFIRM=1 skips the TUI modal."),
    },
    "command_allowlist": F([], "Permanently allowed dangerous command patterns (added via \"always\" approval)."),
    "quick_commands": F({}, "User-defined quick commands that bypass the agent loop (type: exec only)."),
    "platform_hints": F({}, "Per-platform system-prompt hint overrides, keyed by platform name (whatsapp, slack, telegram, ...). Value: {\"append\": text} keeps the built-in hint and appends; {\"replace\": text} substitutes it; a bare string is shorthand for append. `replace` wins over `append` if both are given."),
    # Plugin system. `enabled`/`disabled` (`hermes plugins enable|disable`) and
    # `disabled_by_update` (pm.plugin_eviction: plugins an update turned off, retried by later
    # updates) are omitted so an empty default never clobbers a user's lists.
    "plugins": {
        "clone_timeout_seconds": F(300, "Deadline (seconds) for one plugin Git clone, fetch or checkout (capped at 1h)."),
        "hook_callback_timeout": F(30, "Wall-clock cap (seconds) for one in-process Python plugin hook callback; shell hooks keep their own per-entry `timeout`. 0 = no cap (sync call on agent thread). Max 600."),
        "load_timeout_seconds": F(10, "Deadline (seconds) for one plugin's import + register() at load. A plugin that overruns it is skipped with the reason \"load timed out\" and the rest keep loading; the stuck worker thread is abandoned. 0 = no deadline (load inline). Max 600."),
        "auto_update_check_hours": F(24, "Read-only plugin update-check cadence, hours (gateway tick; 0 disables). Applying stays explicit: `hermes plugins update <name>`, or auto_apply below (catalog and tracked git plugins, scan-gated by that same pipeline)."),
        "auto_apply": F(False, "Opt-in unattended apply (`hermes plugins auto-update on`, Desktop's Plugins tab): catalog + tracked git plugins, same scan/consent pipeline as the manual update (never a widened pin)."),
        "isolation": F("in_process", "Where third-party Python plugins run. in_process: imported into Hermes (default). host: one plugin-host process per profile runs them and they reach Hermes only through ctx (a crashing or hanging plugin takes down its host, which restarts; Hermes keeps running). Bundled plugins stay in-process; `hermes plugins validate` says whether a plugin can run in the host."),
        "host": {
            "launcher": F([], "argv prefix the plugin host runs under, e.g. a sandbox runner. [] = plain subprocess."),
        },
        "mcp_tools": F({}, "per-server include/exclude overrides for plugin MCP servers"),
    },
    "hooks": F({}, "Shell-script hooks: event name (pre_tool_call, post_tool_call, pre_llm_call, subagent_stop, ...) -> list of {matcher, command, timeout}. First run of a new command prompts for consent; approvals persist in ~/.hermes/shell-hooks-allowlist.json. Schema + examples: apps/docs/content/en/user-guide/features/hooks.md."),
    "hooks_auto_accept": F(False, "Auto-accept shell-hook registrations without a TTY prompt (also --accept-hooks or HERMES_ACCEPT_HOOKS=1). Gateway/cron/non-interactive runs need one of these to pick up newly-added hooks."),
    "personalities": F({}, "Custom personalities: {\"name\": \"system prompt\"} or {\"name\": {\"description\", \"system_prompt\", \"tone\", \"style\"}}."),
    # Login policy (credentials themselves live in auth.json / .env).
    "auth": {
        "adopt_external_logins": F(True, "Borrow and refresh the Codex CLI (~/.codex/auth.json) and Claude Code (~/.claude/.credentials.json) logins automatically when Hermes has no usable login of its own. Their refresh tokens are single-use and rotate, so two programs on one login can log each other out; set false to make Hermes use only its own logins (`hermes auth add <provider>`). `hermes auth add openai-codex` still offers the import interactively."),
        "codex_login_flow": F("device_code", "How `hermes auth add openai-codex` / `hermes model` sign in to OpenAI Codex. \"device_code\" (default): open a URL, enter a code. \"browser\": authorization-code + PKCE on the loopback listener http://localhost:1455/auth/callback (the redirect OpenAI registered for the Codex client) — for organizations that disable the device-code grant. Falls back to device code when that port is busy. `hermes auth add openai-codex --browser` opts in for one login without changing this key."),
    },
    # Security: URL/private-network guards, redaction and approval presentation.
    "security": {
        "allow_private_urls": F(False, "private IPs for web/vision/media + cloud/CDP browsers; not local/sidecar Chromium"),
        "fake_ip_ranges": F([], "CIDR blocks a local TUN proxy answers DNS with (Mihomo/Clash fake-ip, Surge enhanced). Answers inside these blocks are the proxy's sentinels, not internal hosts, so the guard dials them instead of rejecting them as private. Empty = normal private-address verdict."),
        "redact_secrets": F(True),
        "redact_phone_numbers": F(True, "false: E.164 numbers shown in replies/chat only, never other secrets"),
        "allow_data_training_tiers_noninteractive": F(False, "Ack for unattended model overrides on a vendor-trains-on-prompts tier (startup still warns)."),
        # Human-approval presentation transport. "builtin" = CLI/TUI/gateway/ACP surfaces; a
        # plugin transport is used only when named explicitly. Transport timeout/error/invalid
        # response DENIES unless transport_fallback is "builtin". Presentation only: plugins
        # cannot detect, suppress, or auto-approve commands outside a correlated human response.
        "approval": {
            "transport": F("builtin"),
            "transport_fallback": F("deny"),
        },
        "protected_instruction_files": F(True, "Writes to agent-instruction files (AGENTS.md/CLAUDE.md/SOUL.md/.cursorrules, project-local .hermes config) always need human approval, even under yolo. Extra patterns are fnmatch globs on the basename (e.g. \"*.mdc\")."),
        "protected_instruction_extra_patterns": F([]),
        "website_blocklist": {
            "enabled": F(False),
            "domains": F([]),
            "shared_files": F([]),
        },
        "acked_advisories": F([], "IDs of supply-chain advisories the user has read and acted on; acked ones stop the startup banner. Add via `hermes doctor --ack <id>`; remove by editing the list. Catalog: hermes_cli/security_advisories.py."),
        "allow_lazy_installs": F(True, "Lazy-install opt-in backend packages from PyPI when a backend that needs them is first enabled (e.g. `elevenlabs`). False = require explicit pip install for everything beyond the base set (restricted/audited/air-gapped environments)."),
    },
    "cron": {
        "catch_up_missed": F(True, "False skips recurring misses beyond the local grace window."),
        "allow_agent_scheduling": F(False, "Let cron-spawned agents use the cronjob toolset (the \"cron-librarian\" pattern). Off by default: policy-denied in cron context to prevent unattended scheduling loops. Jobs created this way are user-owned in the same flat jobs table. Interactive toolsets (messaging/clarify) stay denied in cron regardless."),
        "preflight": F(True, "Pre-dispatch validation: before building any agent machinery, verify the provider API key resolves (unless a fallback chain exists), attached skills are ready, and delivery platforms are configured. Failure -> last_status=blocked_config, ONE alert, no LLM call. False = fail during the run instead."),
        "model": F("", "Default model for cron jobs (WHAT model runs). Fire-time resolution: per-job pin > cron.model > model.default (the main agent model). An unpinned job follows the main model on every run; cron.model decouples the whole fleet from chat. \"\" = fall through.", kind=Kind.TEXT),
        "model_provider": F("", "Inference provider paired with cron.model (NOT the scheduler provider below). \"\" = resolve from global config."),
        "provider": F("", "Cron SCHEDULER provider (WHEN a due job fires). \"\" = built-in in-process 60s ticker. Name an installed provider (plugins/cron_providers/<name>/ or $HERMES_HOME/plugins/ <name>/), e.g. \"chronos\" (NAS-mediated managed cron for scale-to-zero). An unknown or unavailable provider falls back to the built-in so cron never loses its trigger.", kind=Kind.TEXT),
        # Chronos settings; consulted only when provider == "chronos". All non-secret — the
        # agent holds NO scheduler credentials (provision reuses the Nous Portal token).
        "chronos": {
            "portal_url": F("https://portal.nousresearch.com", "NAS/portal base URL that arms/cancels one-shots and mints the inbound fire JWT (used as the expected issuer)."),
            "callback_url": F("", "This agent's publicly reachable base URL; NAS POSTs {callback_url}/api/cron/fire. \"\" -> Chronos unavailable, resolver falls back to the built-in ticker."),
            "expected_audience": F("", "Expected JWT audience (e.g. \"agent:{instance_id}\")."),
            "nas_jwks_url": F("", "NAS JWKS URL for verifying the fire JWT signature. \"\" -> the fire endpoint refuses all tokens (never an unsigned decode)."),
        },
        "wrap_response": F(True, "Wrap delivered cron responses with a task-name header and \"The agent cannot see this message\" footer. False = clean output."),
        # Delivery behaviour for cron output sent through a live gateway adapter.
        "delivery": {
            "notify": F(True, "Mark cron deliveries FINAL so the platform pushes them (Telegram's \"important\" mode otherwise sends with disable_notification=True and briefs look undelivered). False = silent, no-push deliveries."),
        },
        "mirror_delivery": F(False, "Make cron deliveries CONTINUABLE (user can reply to a brief with it in context). False keeps deliveries isolated to the job's session; per-job `attach_to_session` overrides. Thread-capable platforms (Telegram topics, Discord/Slack threads) get a seeded thread per job via create_handoff_thread; DM-only platforms mirror the brief into the target DM session. Appended at a turn boundary via mirror_to_session, cached system prompt untouched. User-written bare platforms address home conversations, unlike `all` broadcast expansions, which do not gain mirror eligibility."),
        "max_parallel_jobs": F(None, "Max due jobs run in parallel per tick. None/0 = unbounded (thread count only); 1 = serial. Env override: HERMES_CRON_MAX_PARALLEL.", kind=Kind.INT),
        "output_retention": F(50, "save_job_output keeps the N most recent .md files per job; 0 or negative disables pruning (for externally managed cleanup)."),
        "script_timeout_seconds": F(3600, "Timeout (seconds) for a no-agent cron script. Env: HERMES_CRON_SCRIPT_TIMEOUT. Keep in sync with cron.scheduler._DEFAULT_SCRIPT_TIMEOUT."),
        "session_db_timeout_seconds": F(10, "Timeout (seconds) for SessionDB() init inside cron jobs: state.db open/migrate has no timeout of its own against a wedged sqlite3.connect, and an unbounded hang wedges the job's dispatch guard forever. Env: HERMES_CRON_SESSION_DB_TIMEOUT. 0 = unlimited."),
        "media_send_timeout_seconds": F(300, "Timeout (seconds) per media attachment send during gateway delivery; large attachments (long TTS audio, big exports) need more than 30s. Env: HERMES_CRON_MEDIA_SEND_TIMEOUT. Keep in sync with cron.scheduler._DEFAULT_MEDIA_SEND_TIMEOUT."),
        "require_restart_safe_scope": F(False, "Managed systemd gateway with no user session (containers, no linger): false runs cron jobs as a direct external subprocess (warns once; no cgroup isolation), true fails closed with the enable-linger remedy. Kanban always requires a scope."),
        "failure_repeat_alert_hours": F(6, "A job failing with the SAME error alerts once, then stays silent for this many hours before one reminder ping (the run is still recorded; `hermes cron incidents` shows it). A green run or a different error alerts again immediately; `hermes cron incidents ack` silences a signature for good. 0 = re-alert on every failing run. Keep in sync with cron.scheduler.DEFAULT_FAILURE_REPEAT_ALERT_HOURS."),
    },
    # Kanban multi-agent coordination. The dispatcher ticks every N seconds, reclaims stale
    # claims, promotes dependency-satisfied todos to ready, and fires `hermes -p <assignee> chat
    # -q ...` per claimable task. Run ONE dispatcher per profile; two on the same kanban.db race
    # for claims.
    "kanban": {
        "auto_subscribe_on_create": F(True, "Auto-subscribe the originating gateway/TUI session to completion + block events when kanban_create is called from a session with a persistent delivery channel. Disable for profiles that prefer explicit kanban_notify-subscribe calls per task."),
        "notify_in_gateway": F(True, "Poll and deliver Kanban subscriptions from this gateway. Disable on profiles that do not own notification subscriptions to avoid an idle five-second board probe."),
        "dispatch_in_gateway": F(True, "Run the dispatcher inside the gateway process (~300µs per idle tick). False only if you run it as a separate unit or don't want the gateway spawning workers."),
        "review_dispatch": F(True, "Auto-claim tasks in the review column and spawn the assigned profile with the bundled sdlc-review skill. Disable where every review is done manually from the dashboard."),
        "dispatch_interval_seconds": F(60, "Seconds between dispatcher ticks. Lower = snappier pickup; higher = less SQL pressure."),
        "failure_limit": F(2, "Auto-block after this many consecutive non-success attempts (spawn_failed, timed_out, crashed) for the same task/profile. Reassignment resets the streak."),
        "worker_log_rotate_bytes": F(2097152, "Worker stdout/stderr log rotation at spawn time (2 MiB + one backup). Raise to keep more early failure evidence from long-running workers."),
        "worker_log_backup_count": F(1),
        "orchestrator_profile": F("", "Profile for the root/orchestration task after Triage decomposition; \"\" = default profile. Does not control the decomposer LLM path (see auxiliary.kanban_decomposer)."),
        "default_assignee": F("", "Assignee when the orchestrator can't match one to an installed profile; \"\" = default profile. A task never ends up with assignee=None."),
        "max_in_progress": F(None, "Global cap: positive int = the HOST never has more than N tasks 'running' across all boards and both dispatch lanes. None = ~MemTotal / 512 MiB clamped to [2, 8]; where MemTotal is unreadable (macOS/Windows) None means no cap. Global concurrency cap: when set to a positive int, the HOST never has more than N tasks in 'running' at once — counted across every active board and across both the ready and review dispatch lanes (workers are OS processes sharing one machine's memory, so the cap bounds the machine, not each board; OOF-30). Unset (None) means \"derive from system memory\" (OOF-30/OOF-77): the dispatcher caps concurrency at roughly MemTotal / 512 MiB, clamped to [2, 8] — e.g. 2 workers on a 1 GiB VM. On hosts where total memory can't be read (macOS/Windows), unset falls back to no cap. Set an explicit value to override the derived default in either direction.", kind=Kind.INT),
        "max_in_progress_per_profile": F(None, "Per-profile cap: positive int = no single profile runs more than N workers even if the global caps allow; blocked tasks defer to the next tick. None = no per-profile cap. Useful when fan-out would saturate one profile's model/API quota/browser pool. Unset (None) means \"no per-profile cap\" — backward-compatible with existing installs. Useful for fan-out workflows that would otherwise saturate one profile's local model / API quota / browser pool while leaving other profiles idle.", kind=Kind.INT),
        "dispatch_profiles": F(None, "Per-home claim allowlist for boards shared across Hermes homes: profile names this home's dispatcher may claim (list or comma-separated string). None = any existing profile is claimable. Set = fail-closed (an empty list claims nothing). Every home has a root profile named \"default\", so on a shared kanban.db every home can otherwise claim default-assigned cards."),
        "auto_decompose": F(True, "Auto-run the decomposer on Triage tasks every tick. False = manual via `hermes kanban decompose <id>` or the dashboard's Decompose button."),
        "auto_decompose_per_tick": F(3, "Max triage tasks decomposed per tick, bounding the aux-LLM burst from a bulk load. Excess defers to the next tick."),
        "dispatch_stale_timeout_seconds": F(14400, "Running tasks with no heartbeat (last_heartbeat_at) for this many seconds are reclaimed to ready on the next tick; a still-running local worker is terminated first. 0 = off."),
        "reconcile_orphans": F(True, "Each tick, requeue 'running' cards with broken claim bookkeeping (claim_lock or claim_expires NULL with a dead worker) that TTL/crash/stale recovery can't see. False keeps orphans frozen for manual forensics."),
        "done_sub_retention_days": F(30, "Notify subscriptions survive `done` (completion is reversible) and are removed on archive. On boards that never archive, the notifier GC purges subscriptions for tasks done with no activity for this many days so stale rows aren't scanned forever. 0 = off."),
    },
    # Bot Mode cross-connection relay (bots/relay.py): envelopes queued by message_agent for
    # agents on other connections wait in an on-disk outbox until the Desktop drains them.
    "bot_mode": {
        "envelope_ttl_seconds": F(900, "Drain-time TTL (seconds): older envelopes are NOT delivered on drain; the sender gets an error reply (reason 'queued_expired') so a DM can't land hours late as a zombie. 0 = no drain-time expiry (the 6h stale-artifact sweep still applies)."),
        "turn_wait_seconds": F(120, "How long a second delivery into a busy target profile queues behind the current turn before failing with a structured 'target_busy' error. Deliveries are serialized per profile with a cross-process file lock."),
    },
    # execute_code settings (programmatic tool calls).
    "code_execution": {
        "mode": F("project", "project = run in the session cwd with the active venv/conda python so project deps and relative paths resolve. strict = isolated temp dir with hermes-agent's own python (sys.executable): max isolation, project deps/relative paths won't work. Env scrubbing (*_API_KEY, *_TOKEN, *_SECRET, ...) and the tool whitelist apply in both modes."),
        "kernel_idle_timeout": F(1800, "Session kernels are always on locally (`kernel_mode` is ignored) and remotely (tools/code_kernel_remote.py; a backend that cannot spawn a kernel fails open to per-call). One kernel per (session owner, mode, interpreter, cwd, tool-set) keeps state across calls and turns; subagents get their own. Kernels die with the session, after kernel_idle_timeout idle seconds, or by LRU eviction past max_session_kernels. A timed-out/interrupted cell kills the kernel; env is frozen at spawn (reset=true after changing passthrough). Tool RPC authority (approval, session, allow-list, call budget) is rebound per cell — that runtime boundary is the cross-cell enforcement."),
        "max_session_kernels": F(4),
    },
    # Tool Search replaces deferred tools in the model-facing array with the tool_search /
    # tool_describe / tool_call bridges and surfaces them on demand. Working-set core tools stay
    # eager, while the explicit ``defer`` list below may include cold, event-triggered built-ins
    # as well as plugin/MCP tools.
    "tools": {
        "tool_search": {
            "enabled": F("auto", "Tiered: tier 0 (no deferred tools) = everything eager; tier 1 = bridge + a name+description manifest when it fits the budget (degrades to names-only); tier 2 (over budget even names-only, e.g. ~3,300-tool APIs) = bare bridge + a one-line-per-server summary (name + tool count). \"auto\"|\"on\" = activate when at least one deferred tool exists (\"auto\" is an alias of \"on\" today, reserved for a future budget-gated mode; keep it the default so explicit \"on\"/\"off\" pins are unaffected). \"off\" = pass-through, no bridge."),
            "threshold_pct": F(5, "Listing budget as % of the model's context length; effective budget = min(this % of context, listing_max_tokens). Range 0..100."),
            "search_default_limit": F(5, "Hits per query when the model omits `limit`. Range 1..max_search_limit."),
            "max_search_limit": F(25, "Hard upper bound the model may request via `limit` (per query). Range 1..50."),
            "listing": F("auto", "Catalog listing embedded in the bridge description (name + first sentence ≤60 chars, grouped by server/toolset). \"auto\" = include when it fits (falls back to names-only, then bare tier-2 bridge); \"on\" = same rendering, explicit intent; \"off\" = always the bare bridge."),
            "listing_max_tokens": F(4000, "Absolute cap on the embedded listing in tokens (chars/4), regardless of context size. Range 200..60000."),
            "defer": F(["computer_use", "session_search", "image_generate", "todo_list", "process_manage", "cronjob_manage", "browser_vault", "text_to_speech", "drive_preview", "gui_tour", "desktop_preview", "annotate_preview", "manage_catalog", "show_tip", "desktop_project", "close_terminal", "set_theme", "read_terminal", "read_window_below", "focus_pane"], "Tools replaced by the bridge by default. This list intentionally includes cold, event-triggered built-ins; an explicit list replaces it wholesale and [] keeps every tool eager. The runtime fallback in tools/deferral.py derives from this value."),
        },
        # Remote connector discovery/lifecycle through the Nous tool gateway. The flag is the
        # user's off switch; availability additionally requires the portal sign-in every managed
        # tool gates on.
        "connectors": {
            "enabled": F(True),
        },
    },
    # File logging to ~/.hermes/logs/: agent.log captures INFO+, errors.log WARNING+.
    "logging": {
        "level": F("INFO", "minimum level for agent.log: DEBUG, INFO, WARNING"),
        "max_size_mb": F(5, "max size per log file before rotation"),
        "backup_count": F(3, "rotated backups to keep"),
    },
    # Remote model-catalog manifest: curated OpenRouter / Nous Portal model lists fetched from
    # this URL (falls back to the in-repo snapshot on network failure), so picker lists update
    # without a release. Default URL is served by the docs-site GitHub Pages deploy.
    "model_catalog": {
        "enabled": F(True),
        "url": F("https://hermes-agent.nousresearch.com/docs/api/model-catalog.json"),
        "ttl_minutes": F(20, "Disk cache TTL in minutes. The gateway refreshes in the background on this cadence; the CLI refetches on the next /model or `hermes model` once the cache is older. Network failures silently use the stale cache. Legacy `ttl_hours` is honoured if set."),
        "providers": F({}, "Per-provider override URLs for self-hosted curation lists using the same schema, e.g. providers: {openrouter: {url: https://example.com/my-curation.json}}."),
    },
    "model_overrides": F({}, "Per-model metadata overrides. Fields: context_window, supports_tools, supports_vision, supports_reasoning, model_family. <provider>.<model_id> wins over models.dev/OpenRouter/hardcoded defaults for the fields it sets (chain order in agent/model_metadata.py). <provider>._default and top-level _default fill gaps ONLY for models the catalog does not know, so they never clamp known models. Unknown ids start from safe defaults (200K context, tools on) and get patched; supports_vision / supports_reasoning stay UNKNOWN (fail-open) unless the override sets them — a context_window-only entry must not turn into \"text-only\" and hide vision_analyze / reasoning controls. Provider keys: Hermes or models.dev id; model ids match case-insensitively. Example: {\"custom:my-local-vllm\": {\"my-llava-model\": {\"context_window\": 8192}}} Semantics: 1. NOTE: an explicit model.context_length (global) and a custom_providers per-model context_length are user settings at other layers and are consulted in the resolution chain order documented in agent/model_metadata.py. 2."),
    # models.dev registry (context windows, capabilities, pricing, modalities): fetched on
    # startup, served from cache, refreshed by a background daemon with ETag conditional GET.
    # Override `url` to point at a mirror (e.g. behind a corporate proxy).
    "models_dev": {
        "url": F("", "empty = default https://models.dev/api.json"),
    },
    "network": {
        "force_ipv4": F(False, "Force IPv4. With broken/unreachable IPv6, Python tries AAAA first and hangs for the full TCP timeout before falling back. True skips IPv6 entirely."),
    },
    # Gateway monitoring: service health + redacted operational diagnostics exported over OTLP
    # to an operator endpoint (OTEL Collector, DataDog, ...). Content-free by construction: no
    # prompts, messages, tool args/results, session history, usage analytics, audit logs, or
    # trajectories. Nothing is collected or sent until enabled with an endpoint.
    "monitoring": {
        "install_id": F("", "Stable install identifier on exported signals so operators can tell instances apart. \"\" = mint a fresh UUID on first use; clear it to rotate. Carries no account identity."),
        # Gateway health & diagnostics export.
        "gateway_health_export": {
            "enabled": F(False),
            "metrics_enabled": F(True),
            "diagnostic_events_enabled": F(True),
            "warning_error_events_enabled": F(True),
            "export_interval_seconds": F(60),
            "logs_export_interval_seconds": F(5),
            "resource_attributes": {
                "service.name": F("hermes-gateway"),
                "deployment.environment.name": F("production"),
            },
        },
        # OTLP destination. headers_env maps header names to ENVIRONMENT VARIABLE NAMES (never
        # secret values); values are read from the environment at export time.
        "export": {
            "otlp": {
                "enabled": F(False),
                "endpoint": F(""),
                "headers_env": F({}),
            },
        },
    },
    # Native hosted-room Discussion ceilings, shared by all members per discussion. Positive
    # integers only (no unlimited/0). Read from the root owner's config at service startup for
    # all hosted rooms; restart the owning service after changing them.
    "hosted_rooms": {
        "discussion": {
            "max_rounds": F(3),
            "max_messages": F(10),
        },
    },
    # Gateway settings (messaging platforms: Telegram, Discord, Slack, ...).
    "gateway": {
        "unmanaged_idle_exit_seconds": F(600, "client-auto-started gateway only; 0 disables"),
        "api_port": F(0, "native clients' private loopback listener; 0 = ephemeral, pin it for an OS sandbox"),
        "signal_interrupt_grace_timeout": F(1, "Seconds a SIGTERM-interrupted agent unwinds before teardown (short: service stop budgets)."),
        "service_install_choice": F(None, "null | install | decline; never authorizes ordinary launch installation."),
        "delivery_ledger": F(True, "Durable delivery-obligation ledger: final responses are recorded in state.db around the platform send; a gateway that died between finalize and platform ACK redelivers on next boot (ambiguous cases carry a \"recovered reply — may be a duplicate\" marker; at-least-once). Disable to lose in-flight final responses."),
        "platform_connect_timeout": F(30, "Seconds the gateway waits for a single messaging platform to finish connecting during startup (and on reconnect). Discord in particular can blow past the old fixed 30s when an account has many slash commands to sync. Raise this if your gateway hits \"discord connect timed out\" / \"Timeout waiting for connection to Discord\" restart loops. ``0`` or negative disables the timeout entirely (wait indefinitely). Bridged to HERMES_GATEWAY_PLATFORM_CONNECT_TIMEOUT, which wins if set explicitly."),
        "loop_watchdog": F(True, "Event-loop liveness watchdog: a daemon thread probes the asyncio loop; after consecutive missed probes it dumps all-thread stacks and hard-exits with the service-restart code so systemd/launchd revives the process instead of leaving a wedged-but-alive zombie. Set to false to disable."),
        "loop_watchdog_probe_interval_s": F(30.0, "Watchdog tuning (defaults mirror gateway/shutdown_watchdog.py): probe_interval = seconds between probes; probe_timeout = seconds before an unprocessed probe counts as a miss; max_strikes = consecutive misses before hard-exit 75 (~90-120s of sustained loop block at the defaults)."),
        "loop_watchdog_probe_timeout_s": F(10.0),
        "loop_watchdog_max_strikes": F(3),
        "sessiondb_loop_guard": F("off", "Debug: flag SessionDB calls made on the event loop (\"warn\" logs each site once, \"raise\" fails it)."),
        "allow_all_users": F(False, "Allow all users without allowlists (security opt-in)."),
        # Bot-to-bot loop guard: max_events per window before a cooldown; max_hops bot messages
        # per exchange.
        "bot_loop_guard": {
            "enabled": F(True),
            "max_events": F(20),
            "window_seconds": F(300),
            "cooldown_seconds": F(600),
            "max_hops": F(4),
            "bot_replies_expect_reply": F(False),
        },
        "startup_watchdog": F(True, "Startup-liveness watchdog: stdlib-only daemon thread armed at process entry that hard-exits 75 if the loop isn't live within the deadline. Armed before config loads, so run_gateway() bridges these to HERMES_STARTUP_WATCHDOG / HERMES_STARTUP_WATCHDOG_TIMEOUT_S and re-arms the live handle; explicit env wins."),
        "startup_watchdog_timeout_seconds": F(300),
        "write_sessions_json": F(True, "Keep writing the legacy ~/.hermes/sessions/sessions.json mirror of the routing index (primary copy: state.db gateway_routing table). True for external tooling and downgrade safety; False stops producing the file."),
        "multiplex_profiles": F(True, "One gateway for every profile on this host: the DEFAULT profile's gateway also connects each named profile's bots (their own .env / config.yaml, per-profile secret scope) and stamps the profile into session keys. This is the ONLY supported topology — there is no `false` opt-out any more: an explicit `false` still parses (it is the runtime mode flag every scoped code path reads) but is warned about and IGNORED for process topology, and `hermes gateway migrate --multiplex` folds any per-profile fleet that is left. An UNSET key is a request, not a verdict: at boot the gateway runs the migration preflight and stays standalone (logging why) while a secondary still runs its own gateway or a blocker exists, then converges once that is resolved. TWO things DO change on a host that had pinned `false`, and neither is a process: • INGRESS — `/p/<profile>/` on the default listener goes 404 -> served (gateway/api_server.py::_resolve_request_profile, gateway/webhook.py). A host that opted out GAINS that HTTP surface; it is authenticated exactly like the default profile's, but it is new reachable surface, so audit any reverse proxy that assumed /p/ was dead. • SECRET SCOPE — eager multi-profile activation no longer consults the flag (tui_gateway/launch_profile_policy.py), so a host with a leftover servable profile dir flips eager=false/reads-open -> eager=true/fail-closed: an UNSCOPED `get_secret` now raises UnscopedSecretError, and a key that lives ONLY in the unit's `Environment=` (no .env) disappears from file-built scopes. A genuinely single-profile host never activates and is byte-identical. Two profiles configuring the same bot token cannot be served together — the duplicate adapter is parked; `hermes profile create --clone` therefore leaves messaging channels behind unless --clone-channels is passed."),
        "auto_multiplex_migration": F(True, "May `hermes update` fold this install onto a multiplexed default gateway by itself? True (the default) keeps today's behaviour: a multi-profile install whose secondaries run their own gateways is migrated automatically after an update when nothing blocks it. Set to False to choose WHEN you converge, not whether: the fold is left to you to run by hand (it is not an opt-out from the one-gateway-per-host model, which has none). Only the AUTOMATIC path reads this: `hermes gateway migrate --multiplex` is explicit and proceeds."),
        "profile_routes": F([], "Route inbound chats of the default profile's bots to another profile (gateway/profile_routing.py): [{profile, platform, chat_id|user_id|guild_id|...}]. Most-specific match wins; only read by the multiplexing default gateway."),
        # Scale-to-zero idle TIMEOUT only. When an instance is opted in via the NAS "Labs"
        # toggle (HERMES_SCALE_TO_ZERO env stamp) AND messaging is relay-only/absent AND a
        # wakeUrl is registered, the relay transport goes dormant so the platform (e.g. Fly
        # autostop) can suspend the machine; it wakes on the wakeUrl poke. Enablement is the
        # Labs toggle, never a config key. 0/negative = default.
        "scale_to_zero": {
            "idle_timeout_minutes": F(2),
        },
        # Auto-resume restart-loop breaker. A supervisor-revived gateway auto-resumes the
        # SIGTERM-interrupted session; if that turn keeps triggering the kill, boots no more
        # than `max_gap_seconds` apart (floored by `window_seconds`) chain, and after
        # `max_restarts` auto-resume is SKIPPED for that boot (inbound messages still served).
        # Gap-based chaining also catches SLOW ~150s crash cycles. max_restarts=0 disables.
        "restart_loop_guard": {
            "max_restarts": F(3),
            "window_seconds": F(60),
            "max_gap_seconds": F(300),
        },
        # Respawn-storm circuit breaker (complements restart_loop_guard): counts (re)starts in a
        # sliding window and sleeps an exponential backoff before booting so a crash-looping
        # supervisor can't hammer the process. max_starts <= 0 disables. Env escape hatches:
        # HERMES_GATEWAY_MAX_STARTS / HERMES_GATEWAY_START_WINDOW_S.
        "respawn_storm": {
            "max_starts": F(5),
            "window_seconds": F(120),
        },
        # Prefix user messages IN THE MODEL'S CONTEXT with a timestamp (e.g. "[Tue 2026-04-28
        # 13:40:53 CEST]") for temporal awareness. Persisted transcripts stay clean (timestamp
        # is message metadata regardless), so enabling later surfaces past send-times too.
        "message_timestamps": {
            "enabled": F(False),
        },
        "max_inbound_media_bytes": F(134217728, "Max bytes of inbound image/audio/video the gateway buffers into RAM and caches to disk. Media is read fully into memory first, so unbounded uploads (Discord Nitro: 500 MB) or huge remote URLs (incl. image URLs in agent replies) can OOM-kill constrained deployments. Enforced in gateway/platforms/base.py for every adapter. 0 = no cap. Default 128 MiB."),
        "trust_env": F(True, "Let adapters read HTTP_PROXY/HTTPS_PROXY/NO_PROXY/SSL_CERT_FILE from the environment and auto-detect generic/macOS system proxies. False when the gateway inherits a proxy it must not use (e.g. a scheduled task picking up a Clash/V2Ray HTTP_PROXY -> \"Cannot connect to host 127.0.0.1:7890\"). Per-platform vars (DISCORD_PROXY, TELEGRAM_PROXY, ...) are still honored."),
        "strict": F(False, "Media delivery. False: any emitted file path is delivered natively unless under the credential/system denylist (/etc, /proc, ~/.ssh, ~/.aws, ~/.hermes/.env, auth.json). True: files must be under the Hermes cache, media_delivery_allow_dirs, or fresher than trust_recent_files_seconds — recommended for public-facing gateways so prompt injection can't exfiltrate host secrets. Bridged to HERMES_MEDIA_DELIVERY_STRICT."),
        "media_delivery_allow_dirs": F([], "Extra roots (project/scratch dirs, mounted shares) from which bare file paths may be uploaded; the Hermes cache is always trusted. List of absolute paths or one os.pathsep-separated string; tildes expanded. Bridged to HERMES_MEDIA_ALLOW_DIRS. Honored in both modes."),
        "trust_recent_files": F(True, "Trust files whose mtime is within trust_recent_files_seconds even outside the cache/ allowlist (e.g. `pandoc -o /tmp/report.pdf`); system paths stay blocked. False = pure-allowlist mode. Bridged to HERMES_MEDIA_TRUST_RECENT_FILES. Only consulted when strict is true."),
        "trust_recent_files_seconds": F(600, "Recency window in seconds; 600 covers a multi-tool turn. Bridged to HERMES_MEDIA_TRUST_RECENT_SECONDS. Only consulted when strict is true."),
        # OpenAI-compatible API server platform (gateway/platforms/api_server.py).
        "api_server": {
            "max_concurrent_runs": F(10, "Max concurrent agent runs. Requests to /v1/chat/completions, /v1/responses, and /v1/runs beyond this get HTTP 429 + Retry-After, bounding CPU/memory/LLM-quota exhaustion from a request flood. 0 = no cap."),
            "history_tool_output_max_chars": F(0, "Cap (chars) on each tool output and tool-call argument string in the stored /v1/responses conversation history used for previous_response_id chaining. The stored history is cumulative, so a few large tool outputs can make one response_store.db write several hundred KB. 0 = store tool outputs verbatim (default: the capped text is what the model is replayed on the next turn)."),
        },
    },
    # Real-time token streaming to messaging platforms (gateway; restart after enabling). Off by
    # default: costs extra edit/draft API calls per response.
    "streaming": {
        "enabled": F(False, "When false, each response is delivered as one final message."),
        "transport": F("auto", "auto = native drafts where supported (Telegram DMs, Bot API 9.5+), edits elsewhere (Discord, Slack, Matrix, Telegram groups); draft = drafts with edit fallback; edit = progressive editMessageText only; off = disabled."),
        "edit_interval": F(0.8, "Minimum seconds between progressive edits (Telegram's ~1 edit/s flood envelope)."),
        "buffer_threshold": F(24, "Flush the buffer once this many chars accumulate, so short replies feel instant."),
        "cursor": F(" ▉", "Cursor glyph appended to the in-progress message."),
        "fresh_final_after_seconds": F(0.0, "Telegram only: when >0, if the preview was visible at least this many seconds the final edit is sent as a fresh message so the timestamp reflects completion."),
    },
    # Automatic cleanup of ~/.hermes/state.db, which otherwise grows without bound and slows
    # FTS5 inserts, /resume listing, and insights queries.
    "sessions": {
        "auto_prune": F(False, "Prune ENDED sessions inactive for retention_days (activity = freshest of live activity / latest message / creation) about once per min_interval_hours at CLI/gateway/cron startup. Open, pinned, or mid-turn sessions are never deleted; stale automation sessions whose process died are *closed*, then get a full retention window before removal. Off by default (deleting history is opt-in). While the user's config.yaml has no auto_prune key, every surface asks once the disk holding state.db runs low (hermes_cli/prune_advisor.py); either answer writes the key and ends the question."),
        "retention_days": F(90, "Inactive days of ended-session history to keep (= `hermes sessions prune`)."),
        "auto_archive": F(False, "Auto-archive (soft-hide, never delete) sessions with no activity for auto_archive_days, once per min_interval_hours. Pinned sessions are exempt."),
        "auto_archive_days": F(3, "Idle days before auto-archive hides a session (only when auto_archive is true)."),
        "show_subagents": F(False, "List delegate_task subagent runs in session lists (desktop sidebar, dashboard, session.list), nested under their parent. Off by default: they are machinery, not conversations."),
        "vacuum_after_prune": F(True, "VACUUM after a prune that deleted rows (SQLite never reclaims disk on DELETE,). It blocks writes (~seconds per 100MB): only at startup, only when ≥1 session went AND freelist/page_count > 25%."),
        "min_vacuum_interval_days": F(30, "Minimum days between VACUUM rewrites; pruning keeps its normal cadence."),
        "min_interval_hours": F(24, "Minimum hours between auto-maintenance runs (tracked in state.db state_meta, shared across processes)."),
        "fts_optimize_notice": F("advise", "Notice about the compact FTS layout (reclaims ~60%+ of state.db). OPT-IN: legacy indexes stay until `hermes sessions optimize-storage` runs, since the rebuild is disk-heavy on large DBs. advise = `hermes update` prints a one-line notice with reclaimable size when a legacy index is detected (a later layout change gets a rebuild notice without a size estimate); require = the same notices worded as REQUIRED (tooling may gate on it); off = none."),
        "search_slow_ms": F(1000, "Slow session-search threshold (ms): searches at/above it log one INFO line with the routing path (fts5 / trigram / like_scan). 0 logs every search. Bridged to HERMES_SEARCH_SLOW_MS."),
        "max_resume_messages": F(20000, "Transcript guards (a runaway 100k+ row session can exhaust memory when materialized at once; 0 disables). Max active messages (across the compression lineage) for interactive resume."),
        "max_export_messages": F(20000, "Max active messages per session for in-memory export (`hermes sessions export`); checked per session, so full-DB backups of small sessions work."),
        "orphan_end_grace_s": F(300.0, "Seconds before a local session with no viewer is ended (resumable) once its turn settles; 0 = never; after a restart also >= 6h idle. Unset: dashboard.ws_orphan_reap_grace_s: 0 / startup_orphan_sweep: false opt out."),
    },
    "onboarding": {
        "seen": F({}),
        "profile_build": F("ask", "first-ever message: ask = offer; off = plain intro only"),
        "run": F(None, "Desktop first run, root profile only (onboarding_run.py): None = fresh install; true = next launch; false = done"),
        "step": F(None, "preferences | model after explicit guide start; None preserves remote eligibility"),
    },
    # Privacy-safe aggregate metrics in this profile's local telemetry dir. Collection
    # (`enabled`) and upload to Nous (`send`) are separate keys that every consent surface sets
    # together; see apps/docs/content/en/developer-guide/relay-shared-metrics.md Appendix A for
    # consent/retention.
    "telemetry": {
        "shared_metrics": {
            "enabled": F(False),
            "send": F(False, "Requires `enabled` (`send` alone logs an error). A package is sent only if its whole period is inside a recorded consent window."),
            "endpoint": F("https://telemetry.nousresearch.com/v1/telemetry", "Ingest endpoint (override for staging/local). Deliberately NOT env- overridable. Non-HTTPS refused unless the host is localhost."),
        },
    },
    "doctor": {
        "live_probe_timeout": F(10, "Per-probe timeout (seconds) for `hermes doctor --live` real-call probes."),
    },
    "updates": {
        "check": F(True, "Passive version/banner checks only; explicit `hermes update --check` remains enabled."),
        "pre_update_backup": F("quick", "Pre-update backup. quick = snapshot small critical state (pairing JSONs, cron jobs, config.yaml, .env, auth.json, profile DBs) into <HERMES_HOME>/state-snapshots/, skipping files >1 GiB; restore via ``/snapshot``. full = quick PLUS a ``hermes backup`` zip in <HERMES_HOME>/backups/ (``hermes import`` restores; slow on large homes; ``--backup`` forces once). off = none (``--no-backup`` forces once). Legacy booleans: true -> full, false -> off. Pre-update safety backup — ONE consolidated mechanism, three modes: Files over 1 GiB (e.g. a bloated state.db) are skipped with a warning so the snapshot stays fast. This is the (wrong-path wipe) safety net."),
        "backup_keep": F(5, "Full backup zips to retain (older pruned after each success; floored to 1 so the newest is always kept). The quick snapshot always keeps exactly 1."),
        "non_interactive_local_changes": F("stash", "Uncommitted source-tree changes during NON-interactive updates (desktop, gateway — no TTY; interactive updates always stash and ask). stash = stash, pull, restore on top (conflicts stay in a git stash). discard = stash and drop after the pull (stash-and-drop, not reset --hard + clean -fd, so ignored paths like node_modules/venv are never touched)."),
        "auto_switch_parked_branch": F(True, "If the checkout is parked on a feature branch and the tree is clean, switch to the update target (commits stay on the branch; a loud notice names it) so non-interactive updates keep working. A DIRTY tree blocks the switch and the code update is SKIPPED with a loud warning. False = never auto-switch."),
        "parked_branch_strategy": F("switch", "Clean parked branch with unmerged commits: switch = move to the update target, commits stay on the branch (never conflicts). update_in_place = for a maintained custom branch: merge origin/<target> INTO it after leaving a pre-update-<stamp> tag; a conflict stops the update cleanly. `hermes update --switch-branch` overrides to switch for one run."),
        "refresh_cua_driver": F(True, "Refresh an installed cua-driver during `hermes update` (best-effort, macOS only). Turn off e.g. on non-admin accounts where /Applications isn't writable."),
    },
    # LSP diagnostics (pyright, gopls, rust-analyzer...) in the post-write lint check of
    # write_file/patch. Runs only when the cwd or edited file is inside a git worktree;
    # otherwise dormant and the in-process syntax check is the only tier.
    "lsp": {
        "enabled": F(True, "False disables the whole subsystem: no servers, no event loop, no cost."),
        "wait_mode": F("document", "document = wait up to wait_timeout seconds for the current file's diagnostics; full = also request workspace-wide diagnostics (slower)."),
        "wait_timeout": F(5.0),
        "warmup_timeout": F(0.0, "Budget for the FIRST request against a workspace whose server is not running yet (spawn + initialize + the server's initial program build; tsserver on a large project can need a minute). Once the client is up, wait_timeout applies again. 0 = same as wait_timeout."),
        "broken_retry_seconds": F(0.0, "After a server fails (spawn error or outer timeout) its (server, workspace root) pair is skipped. 0 = for the process lifetime (until `hermes lsp restart`); N = retried after N seconds, so one transient stall does not silence a workspace forever."),
        "exclude_roots": F([], "Workspace roots (glob patterns, ~ expanded; a bare path also matches everything under it) where no language server runs at all, e.g. one huge monorepo whose server cannot finish in budget, while every other workspace keeps its diagnostics. Must be a list — any other shape logs a warning and skips LSP for every workspace until fixed."),
        "trusted_workspaces": F([], "Directories (~ expanded; everything under an entry counts) whose projects a language server may load code from: the project's own .venv/venv interpreter, node_modules TypeScript SDK, svelte.config.js, build files (cargo, Gradle, mix, ...). The worktree of the launch dir or the session's workspace (hermes -w, a Desktop project, terminal.cwd) is always trusted; in any other checkout (a clone the agent made) only servers that run no project code start, pinned to Hermes-side tools, and the npx tsc / rustfmt lint fallbacks are skipped."),
        "install_strategy": F("auto", "Missing server binaries: auto = install via npm/go/pip into <HERMES_HOME>/lsp/bin/ on first use; manual = only binaries on PATH; off = alias for manual."),
        "package_manager": F("npm", "Node package manager for the npm-recipe servers: npm | pnpm | yarn. Installs still land in <HERMES_HOME>/lsp/node_modules; a configured manager that is not installed, or an unknown value, skips the install (no silent fallback to npm) so a pnpm/yarn supply-chain policy is never bypassed."),
        "idle_timeout": F(600.0, "Idle seconds before a server is shut down (respawned on demand), so long- running processes don't accumulate stale children (hundreds of MB + pipe FDs each) across worktrees. 0 = keep servers for process lifetime."),
        "servers": F({}, "Per-server overrides keyed by registry server_id (pyright, gopls...): disabled: true; command: [\"path/to/server\", \"--stdio\"] (bypasses auto- install); env: {...}; initialization_options: {...} (merged into LSP initializationOptions). A key that is NOT a built-in id declares a custom server (matched before the built-ins): command: [\"my-ls\", \"--stdio\"]; extensions: [\".ext\"]; optional root_markers: [...], language_id: \"...\" (didOpen languageId), description: \"...\". Manual install only."),
    },
    # X (Twitter) Search via xAI's x_search Responses tool. Registers when xAI creds exist
    # (SuperGrok OAuth or XAI_API_KEY) AND the toolset is enabled in `hermes tools`.
    "x_search": {
        "model": F("grok-4.5", "xAI model for the Responses call; any Grok model with x_search access works.", kind=Kind.TEXT),
        "reasoning_effort": F(None, "Reasoning effort for models that support it; null keeps the model default."),
        "timeout_seconds": F(180, "Request timeout in seconds (minimum 30); complex queries can take 60-120s."),
        "retries": F(2, "Retries on 5xx / ReadTimeout / ConnectionError (backoff 1.5x attempt s, cap 5s)."),
    },
    # External secret sources — pull credentials from secret managers at startup instead of
    # storing them in ~/.hermes/.env. Browser credential vault: which login sources
    # browser_vault may draw from. The local encrypted vault (`hermes vault add`, Desktop →
    # Settings → Credential Vault) is always on. External password managers are unlocked per
    # session with a masked master-password prompt; headless sessions (cron, webhook, API) never
    # prompt and see them as locked.
    "vault": {
        "key_storage": F("file", "NEW vault's key: file (0600 vault.key) | keychain (OS; file if none). See `hermes vault key`."),
        # detected managers are login sources unless the user opts out (enabled: false)
        "onepassword": {
            "enabled": F(True, "`op` CLI: Login items with a website URL become fillable handles."),
            "account": F("", "account shorthand for `op --account`; empty = default account."),
            "binary_path": F("", "absolute path to op; empty = PATH."),
            "service_account_token_env": F("OP_SERVICE_ACCOUNT_TOKEN", "Env var holding a service-account token (headless auth, no unlock prompt). Unset = prompt."),
        },
        "bitwarden": {
            "enabled": F(True, "`bw` CLI (Password Manager, not Secrets Manager); run `bw login` once first."),
            "binary_path": F("", "absolute path to bw; empty = PATH."),
        },
    },
    "secrets": {
        # Optional ordering of enabled sources (e.g. [onepassword, bitwarden]); default
        # registration order. Mapped sources (explicit VAR→ref) always beat bulk sources (BSM
        # project dumps); first claim on a var wins, later ones warn. "sources": [],
        "bitwarden": {
            "enabled": F(False, "When false, BSM is never contacted and bws is never auto-installed."),
            "access_token_env": F("BWS_ACCESS_TOKEN", "Env var holding the machine-account token — the one bootstrap secret; lives in ~/.hermes/.env (or the shell), never in config.yaml."),
            "project_id": F("", "UUID of the BSM project to sync from."),
            "cache_ttl_seconds": F(300, "Seconds to reuse a fresh disk/memory cache entry before contacting Bitwarden again. 0 disables fresh-cache reuse."),
            # Last-good fallback for NETWORK/TIMEOUT outages: AES-GCM cache under
            # ~/.hermes/cache/, reused up to max_stale_seconds. Auth failures never fall back.
            "encrypted_cache": {
                "enabled": F(False),
                "max_stale_seconds": F(0),
            },
            "override_existing": F(True, "BSM values overwrite existing env vars, so rotating in Bitwarden takes effect without clearing the matching .env line."),
            "auto_install": F(True, "Auto-download bws into ~/.hermes/bin/ on first use; False = bws must be on PATH."),
            "server_url": F("", "Passed to bws as BWS_SERVER_URL. Empty = US Cloud (bws default); https://vault.bitwarden.eu for EU; your own URL for self-hosted."),
        },
        "onepassword": {
            "enabled": F(False, "When false, the op CLI is never invoked."),
            "env": F({}, "env-var name → op://vault/item/field; each resolved with one `op read`."),
            "account": F("", "Account shorthand / sign-in address for `op read --account`; empty = default."),
            "service_account_token_env": F("OP_SERVICE_ACCOUNT_TOKEN", "Env var holding a service-account token for headless auth (exported to op as OP_SERVICE_ACCOUNT_TOKEN). Unset = interactive/desktop op session."),
            "binary_path": F("", "Absolute path to op, used verbatim (avoids trusting PATH). Empty = PATH."),
            "cache_ttl_seconds": F(300, "Seconds to cache values in-process and on disk; 0 disables BOTH layers."),
            "override_existing": F(True, "Overwrite existing env vars so rotation takes effect; False lets .env win."),
        },
    },
    "paste_collapse_threshold": F(5, "Paste collapse thresholds (TUI + CLI); 0 disables each. threshold: bracketed pastes with this many newlines collapse to a file reference. fallback: same test for terminals without bracketed paste, gated by chars/newlines-added heuristics. char_threshold: single-line pastes this long collapse too."),
    "paste_collapse_threshold_fallback": F(5),
    "paste_collapse_char_threshold": F(2000),
    # Bot Desktop: a headless Xfce screen per profile on the gateway host (Linux), streamed to
    # Hermes Desktop where a human can watch, take over (logins, 2FA, CAPTCHAs) and hand back.
    # `hermes computer-use screen`.
    "bot_desktop": {
        "geometry": F("1440x900"),
        "auto_start": F(False, "Opt-in: start the screen automatically the first time computer_use needs a display on a headless host. Off by default so installing TigerVNC for other reasons never yields a screen nobody asked for; Hermes Desktop's Screen pane offers Start and this toggle."),
        "min_free_memory_mb": F(1536, "Refuse to start below this much free memory (MB), measured on the host or its container cgroup, whichever is tighter. Xvnc + Xfce idle at ~220 MB and a takeover's browser adds 0.5-1 GB, so a screen with one page runs past 1 GB; the kernel OOM killer picks its victim by score, so on a small instance the loser is the dashboard or the gateway rather than the desktop. 0 disables the check."),
        "idle_stop_minutes": F(30, "Stop a screen nobody has used (no computer_use action, browser spawn, viewer or takeover) for this long; it restarts on the next use. Idle Xvnc + Xfce hold ~220 MB, an abandoned browser far more. 0 keeps screens up until stopped."),
        "placement": F("auto", "Where the screen (and with it computer_use and the bot's browser) runs. auto follow the terminal backend: inside the docker / ssh / streaming plugin sandbox when one is configured, on the gateway host when terminal.backend is local. A sandbox backend that cannot host a screen (modal, daytona, vercel) REFUSES rather than quietly running the desktop on the host beside the sandbox you chose for the agent. terminal always inside the terminal backend (error when it cannot host one). gateway always on the gateway host, even with a sandbox terminal: the agent's screen, browser and computer_use then act OUTSIDE the terminal sandbox. Explicit opt-in. The sandbox image needs the desktop stack: nousresearch/hermes-sandbox:desktop."),
    },
    "computer_use": {
        "cua_telemetry": F(False, "cua-driver's upstream PostHog telemetry defaults ON; Hermes sets CUA_DRIVER_RS_TELEMETRY_ENABLED=0 in every child env unless this is true."),
        "autostart": F(False, "Windows only: opt IN to the per-boot cua-driver-serve logon task. False (default) keeps the driver on-demand — Computer Use starts it per session, exactly as on macOS/Linux, and install/enable flows register no scheduled task. True registers (or repairs) the task at install time — needed to drive Windows over SSH, where Session 0 has no interactive desktop (see the computer-use guide)."),
        "native_wayland": F(False),
        "max_image_dimension": F(1456, "Cap driver screenshot longest edge (pixels) via set_config at session start; shrinks SOM multimodal payloads. 0 disables."),
        "capture_after_mode": F("som", "capture_after mode: som = screenshot + overlays; ax = elements only, no PNG (faster); vision = pixels only."),
        "ax_max_elements": F(200, "Bound cua-driver's accessibility-tree WALK on every capture (get_window_state max_elements). _DEFAULT_MAX_ELEMENTS in tools/computer_use/tool.py caps the SURFACED element list at 100 and spills the rest to a cache file, so an unbounded walk pays for nodes the model never sees: measured on macOS (cua-driver 0.28.2, M-series) a 1,444-node Chrome window went 540 ms -> 83 ms and a 456-node Finder window 6.9 s -> 0.6 s at 200, with the returned elements a prefix of the unbounded walk. 0 omits max_elements: driver default (250 nodes on Cua >= 0.35), not unlimited. ~400 keeps the full first 100 visible elements on a pathological tree, at ~1.4 s on Finder; the walk's cost grows with the bound, so keep it in the low hundreds. This caps the nodes COLLECTED, not the walk's wall clock: a target whose AX surface exceeds the driver's own 20 s walk timeout still fails at every bound (measured; a depth bound does not help there either)."),
        "no_overlay": F(None, "Disable cua-driver's cursor overlay, which can peg a core when idle (macOS redraw loop; Linux/WSL2 idle spin). None = auto (off on macOS + headless/ WSL2 Linux, on elsewhere); True = always disable; False = always enable. The overlay shows where agent actions land but can peg a core when idle (macOS vImage redraw loop; Linux/WSL2 idle spin). cua-driver ≥ 0.6.x supports --no-overlay; Hermes also calls set_agent_cursor_enabled(false) after start_session when this is on."),
        "permission_mode": F("standard", "standard = cua-driver's own approval boundary; bounded = no runtime prompts, anything outside capability_manifest fails closed. `unrestricted` is NOT accepted here: it stays on the per-session YOLO toggle so config can't bypass approvals."),
        "capability_manifest": F("", "Path (~ ok) to the reviewed manifest for permission_mode bounded; passed as --capability-manifest. See cua.ai/docs/reference/cua-driver/permission-modes"),
        "allow_unsigned_driver": F(False, "macOS only: allow an UNSIGNED CuaDriver.app for the private-session daemon. False fails closed unless signed with the official com.trycua.driver identity. Only for local driver development from source."),
    },
    # Egress credential-injection proxy (iron-proxy) for remote terminal sandboxes (Docker
    # today): the sandbox sees opaque tokens and iron-proxy swaps in real credentials at egress,
    # so a compromised sandbox leaks only tokens that work behind the trusted proxy. Configure
    # with `hermes egress setup`.
    "proxy": {
        "enabled": F(False, "When false, nothing starts, no docker mounts, no binary installs."),
        "tunnel_port": F(9090, "Tunnel listener port; sandboxes get HTTPS_PROXY=http://<host>:<port>."),
        "auto_install": F(True, "Auto-download the pinned binary into ~/.hermes/bin/; False = iron-proxy on PATH."),
        "credential_source": F("env", "Upstream secret source: env = process env; bitwarden = refetch via `bws secret list` on each proxy restart (requires secrets.bitwarden.enabled)."),
        "enforce_on_docker": F(True, "True: the Docker backend refuses to start a sandbox if the proxy is enabled but not running. False: fall back to direct outbound with real credentials."),
        "allow_env_fallback": F(False, "With credential_source bitwarden, a missing BWS token/project_id or an empty fetch makes the daemon raise. True silently falls back to host env (useful mid-migration). A leftover fail_on_uncovered_providers key is ignored."),
        "upstream_deny_cidrs": F(None, "SSRF deny list. None/empty = loopback, link-local (incl. 169.254.169.254 metadata), RFC1918. Explicit [] opts out (only for hermetic loopback tests)."),
        "extra_allowed_hosts": F([], "Extra allowed upstream hosts beyond the bundled major-provider defaults; wildcards (`*.foo.com`) supported."),
    },
    # Hermes Desktop (Electron) launch options; only affect `hermes desktop`.
    "desktop": {
        "font_family": F("", "CSS font-family for the app's chat and UI text (e.g. \"OpenDyslexic\"). Layered in front of the active theme's own sans stack so missing glyphs still fall through. Empty = the theme's face. The terminal pane is terminal.font_family."),
        "repo_scan_enabled": F(True, "Git repo discovery for the Projects sidebar. Empty roots are a safe no-op; users must explicitly configure roots for filesystem scanning. Session-derived projects remain available."),
        "repo_scan_roots": F([]),
        "repo_scan_exclude_paths": F([]),
        "electron_flags": F([], "Extra Electron flags per launch, e.g. [\"--ozone-platform=x11\"] or GPU workarounds. List of strings; a single string is shell-split."),
        "renderer_max_old_space_mb": F(0, "V8 old-space ceiling (MB) for the renderer, applied as --js-flags=--max-old-space-size=N by the app itself (also for Start-menu / .desktop launches). 0 = Chromium's default limit. A ceiling turns a machine-wide freeze into a bounded renderer reload."),
        "ozone_platform_hint": F("auto", "Linux Ozone backend, bridged to ELECTRON_OZONE_PLATFORM_HINT (explicit env wins). auto = Chromium default; x11 = XWayland, for compositors that ignore always-on-top for Wayland clients (e.g. COSMIC) — also puts the HUD on the solid-window input path; wayland = force a native Wayland surface."),
        "disable_gpu": F("auto", "Bridged to HERMES_DESKTOP_DISABLE_GPU: auto = disable GPU only on remote displays (SSH/VNC/RDP); true = always software rendering (no-GPU VMs where the GPU path hangs); false = always keep GPU on."),
        "password_store": F("auto", "Linux keychain for token storage (Chromium --password-store). auto = detect KWallet (KDE env) or any org.freedesktop.secrets provider via D-Bus; gnome-libsecret|kwallet|kwallet5|kwallet6|basic force one (basic = unencrypted). Bridged to HERMES_DESKTOP_PASSWORD_STORE; ignored off-Linux."),
        "renderer_accessibility": F(True, "Expose the renderer's accessibility tree to the OS (macOS/Windows) so dictation/IME tools that insert text via the accessibility APIs can reach the composer. False bridges to HERMES_DESKTOP_RENDERER_ACCESSIBILITY=0 and skips the tree (perf opt-out)."),
        "manage_launcher_entry": F(True, "Linux: False preserves an existing custom XDG launcher entry; missing entries are still created. True keeps the generated entry current on each launch."),
        "macos_signing_identity": F("", "macOS only: code-signing identity (login-keychain cert; self-signed works) to re-sign locally rebuilt apps so the Designated Requirement — and thus TCC grants — survives updates. Empty = default ad-hoc identifier-pinned signing."),
        "ssh_path": F("", "Windows only: explicit ssh client for SSH connections, the -G config probe and SSH terminals, e.g. \"C:\\\\Program Files\\\\Git\\\\usr\\\\bin\\\\ssh.exe\" when the in-box OpenSSH is missing or broken. Empty = System32 OpenSSH, then Git for Windows' ssh.exe, then PATH. Read by the app before its first window; restart to apply. Ignored off-Windows."),
        # Auto-continue a turn killed by a crash: resuming re-submits the interrupted prompt if
        # fresh; a stale one just shows the recovered partial transcript.
        "auto_continue": {
            "enabled": F(True),
            "freshness_minutes": F(15, "How recent the interruption must be to auto-continue (minutes)."),
            "max_attempts": F(2, "Crash-loop breaker: max automatic re-runs of one interrupted turn."),
        },
    },
    "nous": {
        "keepalive_interval_seconds": F(900, "Upper bound (seconds) on the Nous auth keepalive tick, which derives from the server-issued credential lifetime (raising above it has no effect). 0 disables the keepalive thread."),
        "anthropic_wire": F("chat", "anthropic_wire: which Portal route carries anthropic/* models. \"chat\" = /v1/chat/completions (default for now); \"native\" = /v1/messages, the Anthropic Messages wire (signed thinking passthrough, native cache_control scopes); \"auto\" = start on chat and, per session, switch to native from the first response when the Portal upstream serving the model is one where native is known clean. Native is the better wire but on the OpenRouter-served path it re-writes the previous turn's cache on 14-20% of consecutive calls in concurrent tool loops (measured 2026-09-06; NousResearch/api), so chat is the default until that is fixed."),
        "guest": F(True, "Nous free tier: with no other provider configured, Hermes sets up a free Nous identity on first use (inference on nous/welcome + connectors) and offers `/login` (terminal: `hermes auth upgrade`) to sign in. false turns the free tier off entirely: nothing is set up and nothing is used."),
    },
    # Google Vertex AI (Gemini). Auth is OAuth2 from a service-account JSON or ADC, NOT an API
    # key; the credential path lives in .env (VERTEX_CREDENTIALS_PATH /
    # GOOGLE_APPLICATION_CREDENTIALS). Bridged to VERTEX_PROJECT_ID / VERTEX_REGION.
    "vertex": {
        "project_id": F("", "GCP project ID. Empty → project_id from the service-account JSON (or ADC)."),
        "region": F("global", "\"global\" is required for Gemini 3.x preview models (regional endpoints silently 404); use e.g. \"us-central1\" only if your models are region-pinned."),
    },
    # Managed llama.cpp runtime (docs: user-guide/local-models): official binaries, one
    # supervised llama-server in router mode. No context/VRAM knobs by design.
    "local_runtime": {
        "enabled": F(False, "Off = detection-only (Hermes still finds an external llama-server you run)."),
        "backend": F("auto", "Engine versions and every dependent library are pinned by pm/lock.json. auto = CUDA on NVIDIA, Metal on macOS, Vulkan on other GPUs, else CPU. Explicit: cuda|metal|vulkan|hip|cpu."),
        "models_max": F(4, "Router process: how many models may be resident at once."),
        "port": F(0, "Port for the managed server. 0 = pick a free port at spawn."),
        "detect_ports": F([], "Extra ports detection probes for an external llama-server (besides 8080)."),
    },
}

UNSEEDED = {
    "secrets.sources": F([], "Apply order of the enabled secret sources (e.g. [onepassword, bitwarden]); default "
                         "registration order. Mapped sources always beat bulk ones.", kind=Kind.LIST),
    "secrets.preserve_existing": F([], "Variable names whose existing .env/shell value no secret source replaces.",
                                   kind=Kind.LIST),
    "secrets.profile_alias": F(True, "Under a named profile, a credential-shaped FOO_<PROFILE> from a source also "
                               "fills FOO."),
    "secrets.command.enabled": F(False, "Run secrets.command.command at start-up and apply the KEY=VALUE lines it "
                                 "prints (POSIX only)."),
    "secrets.command.command": F("", "A fast, non-interactive helper run with /bin/sh -c that prints KEY=VALUE lines "
                                 "(keepassxc-cli, secret-tool, cat of a tmpfs file).", kind=Kind.TEXT),
    "secrets.command.helper_timeout_seconds": F(3.0, "Hard timeout for one helper run."),
    "secrets.command.override_existing": F(False, "Helper values overwrite .env/shell values."),
    "terminal.background_on_timeout": F(False, "A foreground command still running at its timeout goes on in the "
                                        "background (notify_on_complete) instead of being cut. Local backend."),
    "model.default": F("", "Model id the main agent uses.", kind=Kind.TEXT),
    "model.provider": F("", "Provider id that serves model.default.", kind=Kind.TEXT),
    "model.base_url": F("", "Endpoint URL for a custom or self-hosted provider.", kind=Kind.TEXT),
    "model.api_key": F("", "Credential for model.base_url; stored in .env.", kind=Kind.TEXT,
                       secret=True),
    "model.key_env": F("", "Name of the env var that holds the model credential.",
                       kind=Kind.TEXT),
    "model.api_mode": F("", "Wire protocol override: chat_completions | anthropic_messages | "
                        "codex_responses.", kind=Kind.TEXT),
    "model.context_length": F(None, "Context window override in tokens.", kind=Kind.INT),
    "model.openai_runtime": F("", "Who runs turns: auto (Hermes' own loop) | codex_app_server (main's Codex "
                              "app-server runtime: not available in this version; turns run on Hermes' own loop).",
                              kind=Kind.TEXT),
    "model.aliases": F({}, "Short names for model ids."),
    "model_aliases": F({}, "Short names for model ids (root form)."),
    "custom_providers": F([], "OpenAI-compatible endpoints (legacy list form of providers)."),
    "plugins.enabled": F([], "Plugins switched on."),
    "plugins.disabled": F([], "Plugins switched off."),
    "model_catalog.excluded_providers": F([], "Providers hidden from the model picker."),
}


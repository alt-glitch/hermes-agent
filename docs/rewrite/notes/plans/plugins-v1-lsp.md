# plugins-v1-lsp: the LSP post-write diagnostics tier and `hermes lsp` (helper of W6 "plugins")

Worktree `_refs/wt2/plugins-v1-lsp` (branch `rw/plugins-v1-lsp`, from `rewrite/first-principles` 697513e950 +
`rw/plugins-v1` bdfa718623). Run through `_refs/wt2/plugins-v1-lsp.sh`. Scratch `_refs/tmp/plugins-v1-lsp/`.

## Merge point

(none yet)

## Design decisions

- **Client library: pygls 3.0.0 (`pygls.lsp.client.BaseLanguageClient`) with lsprotocol 2025.0.0 types.** The
  brief forbids hand-writing the protocol (main hand-wrote `agent/lsp/protocol.py` + client plumbing, 1,000 lines).
  pygls is the maintained Python LSP implementation (Open Law Library), its client side frames JSON-RPC, routes
  server requests/notifications to registered features, and answers unknown server requests with
  MethodNotFound. What it lacks and we add on top: `$/cancelRequest` for an abandoned request (main 0a801dbd65),
  never after `shutdown` or before the initialize result (5f0ea4b73d); draining the server's stderr (pygls pipes
  it and never reads it: a chatty server would block); the whole-process-group kill after the `exit` grace.
- **tsconfig JSONC: json5 0.17.3.** compat's TypeScript-7 check reads tsconfig.json (comments, trailing commas);
  main hand-wrote `_strip_jsonc`. The brief forbids a hand-written parser of outside input.
- **Ownership:** one `Service` per (home, `lsp` settings) shared by every conversation of the process, found
  through a weak rendezvous (the pattern of `tools/browser/persistent.py`): each conversation holds a lease
  (`ConversationState.lsp`, released by `state.on_close`); the last lease shuts the servers and the loop thread
  down. No module singleton, no atexit hook. A config change reaches new conversations (new key).
- **Late verdicts** ride the conversation's next tool result (`Kind.LSP`, TOOL_RESULT/BOUNDARY) or, before the
  turn ends, a hidden user row (`Kind.LSP_UNREAD`, OWN_ROW/IN_TURN), as main's `plugin_live_notes` and
  `turn_stop_gates._late_lsp_verdicts` (at most 3 per turn, waits 5 s). Rendered through `notices.render`
  (the rewrite's envelope; the diagnostics block inside is main's bytes).

## Behaviours from main's code and fix history (each has a test, or a reason it has none)

Gate, roots, trust
- [ ] on by default; `lsp.enabled: false` = no thread, no server (config_defaults:2329)
- [ ] only files in a git worktree: the cwd's worktree when the file is inside it, else the file's own;
      a deleted cwd falls back to the file's worktree (570b3c1a6c, 311123a8da)
- [ ] a directory holding `__init__.py` is never a project root (4dac5f28af)
- [ ] exclude markers gate a server off (typescript skips deno.json projects)
- [ ] trust: the launch dir's and the session's worktree, `lsp.trusted_workspaces`; a repo at/above $HOME never
      counts; a nested clone is not trusted; kanban worker / cron session get no automatic trust
      (59ec281140, e929702021, da2b64304b, f5c754d436)
- [ ] untrusted: only UNTRUSTED_SAFE_SERVERS start; pyright pinned to the operator's interpreter; ty gets
      `untrustedWorkspace`; typescript pinned to Hermes's SDK; svelte `isTrusted: false` (09d14ea130, 8ee5305fdb)
- [ ] `lsp.exclude_roots` globs; a malformed value excludes every root (fails closed) (c545272568)
Servers
- [ ] 30-server registry, extension or basename match, `.blade.php` compound (d4d9b76d8c)
- [ ] custom servers from `lsp.servers.<id>` with `extensions` go first; malformed ones skipped (8420737a82, 894ba961cf)
- [ ] candidates: custom, overridden built-ins, registry order; a disabled server disables its native stand-in
      (`defers_to`); ty declines pyright-configured projects, tsrs declines TS-6 tsconfigs (1a5f5ec638)
- [ ] a server that cannot start hands the same request to the next candidate
- [ ] multi-root servers (ty, pyright) share one process across trusted roots (80fae22bf5)
- [ ] bash-language-server needs shellcheck; vue 2.x + JS tsdk; PowerShell bundle (29c9ff9ba5, 7b83a009a2)
Client
- [ ] document versions are the freshness token: stale diagnostics never reported (a632e68a01, eb09df6ec8)
- [ ] versionless push credited with the current version; version bumped before the send (test_versionless_push)
- [ ] typescript: first push per document is a seed, never fresh
- [ ] push debounce 0.15 s; ContentModified retried 3x with backoff; pull not re-sent when unsupported
- [ ] incremental sync sends a whole-document replace with a UTF-16 end position (d23d6e8218)
- [ ] didChangeWatchedFiles on every open; LRU of 64 documents, evicted ones didClose'd (#62950)
- [ ] stderr drained, one huge line survives (d516575df3, 42a5ae67f4); failure names exit status + stderr tail
      (b4f0553f8e); initialize error keeps its type (81faca2f1c)
- [ ] reader exit retires the client; waits abort on transport death (2f506c2023, 1420176393)
- [ ] `$/cancelRequest` for an abandoned request, none after shutdown or before initialize (0a801dbd65, 5f0ea4b73d)
- [ ] shutdown: `shutdown` + `exit`, 1 s grace, then the whole group killed; a server that honours exit is never
      signalled (51283072ad, b773bcf271, bf52a9519a)
- [ ] cancelled start reaps the spawned server (bf52a9519a)
- [ ] servers get the scrubbed child environment (75a97dfcfe, ea2dae4f4e)
Service
- [ ] broken set per (server, root): lifetime or `broken_retry_seconds`; skip logged once at INFO; other roots
      unaffected (c545272568, d15b17adf5)
- [ ] warm-up budget for a cold root (c545272568)
- [ ] idle reaper (`idle_timeout`, floor 30 s, 0 = never) survives a sweep error; deleted roots reaped
      (d7578018c5, 24a56f027c, d6f1de3f74)
Edit check (write_file / patch)
- [ ] the write never waits on the server beyond ~80 ms (fb55eb6d34, eb8a135063)
- [ ] verdict on the bytes this edit wrote, never another session's later write (ff6a08c96f)
- [ ] baseline only when the verdict has errors; reused from the cached verdict of exactly that text; shifted
      into post-edit lines (19071529f6)
- [ ] checks of a file run one at a time; a newer edit by the same session takes the older over (baseline,
      carried notes); another session queues (f8536de78c)
- [ ] a late verdict goes to the editing session only, at its next tool result or before its turn ends (5 s
      wait, at most 3 notes a turn) (eb8a135063)
- [ ] a late verdict is dropped when the file changed outside the file tools since (test_late_verdict_freshness)
- [ ] LSP runs only when the syntax tier is ok or skipped; never on a non-local backend (test_backend_gate)
- [ ] mixin `self.x` missing-attribute findings dropped (noise.py)
- [ ] typescript: synchronous tsserver diagnostics request first
Report
- [ ] ERROR only, 20 per file + "... and N more", 4000 chars with the elision marker, fields sanitized, path
      attribute escaped (ea9f8bd162); headers as main's
Install
- [ ] recipes pinned to exact versions (cbad6b1329, fa19d9ebf3); staging `<HOME>/lsp/bin`
- [ ] npm is Hermes's own (pm), never the user's (b63c138d78); `lsp.package_manager` npm|pnpm|yarn, unknown
      fails closed (c484be0123, 6cf2f066a8); pnpm reason surfaced (06e76129cd)
- [ ] go install into staging; Python servers into a pm side environment; installer env scrubbed (ea2dae4f4e)
CLI
- [ ] `hermes lsp` (= status), `status [--json]`, `list [--installed-only]`, `install <id>`, `install-all
      [--include-manual]`, `restart`, `which <id>`: output as main's
Logging
- [ ] `hermes.lint.lsp` logger, `lsp[<id>] ...` lines at main's levels, dedup buckets capped at 512

## Progress log


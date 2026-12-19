# `hermes.core`: the public API

Layer 0. Stdlib only; importing a module does no I/O, reads no environment and starts no thread.
Import the module you need (`from hermes.core import home`); the package imports nothing.
Every value type is a frozen dataclass or an `Enum`; parse at your boundary, pass the type inward.

| Module | Code against |
|---|---|
| `home` | **Names**: `ProfileId.parse(raw)` (the one name parser: str, stripped, ASCII, lowercased, `[a-z0-9][a-z0-9_-]{0,63}`; raises `InvalidProfileName`), `ProfileId.entry(dirname)` (a directory entry or None), `ProfileId.DEFAULT`, `RESERVED_NAMES`. **Homes**: `Home(root, profile, path, key)` from `Home.at(path)` (classify a directory) or `Home.of(root, profile)`; `home / "x"`, `home.mkdir(*parts)` (never recreates a deleted named home: `ProfileRetired`), `home.store`. `home_key(path)` is the identity of a directory now. **Resolution**: `resolve(environ, argv_profile=None, *, sticky=True)` is the one reader of `HERMES_HOME`, `-p`, `active_profile` and the platform default (raises `ProfileMissing` with the user-facing message); `env_home(environ)`, `platform_default(environ)`. **Binding**: `bind(home)` (context manager), `current()`, `bound()`, `carry(fn)` (hand the binding to another thread); `set_process_home(home)` / `process_home()`; `push(scope=, home=, secrets=, terminal=)` / `pop(token)` / `binding()` hold scope, home, secrets and terminal policy as one `Binding`. **Store**: `ProfileStore(root)`: `state(id) -> ProfileState` (`LIVE`, `ABSENT`, `SHELL`, `DELETE_INCOMPLETE`, `RETIRED`, `RETIRED_SHELL`), `profiles(include={LIVE})`, `home(id)`, `tomb(id) -> Tomb`, `mark(id, tomb)`, `read_sticky()`, `write_sticky(id)`, `retarget_sticky(old, new)`, `create(id, build)`, `delete(id, prepare=)`, `rename(old, new, prepare=)` (`ProfileExists`, `ProfileRetired`). Helpers: `has_identity(path)`, `owning_profile_home(path)`, `refuses_mkdir(path, root)`, `remove_tree(path)`. `account_home(environ) -> Path`: what `~` means, from the mapping given (never `Path.home()`). |
| `scope` | `Scope(tenant, agent, actor, *, owner, can_administer)`, `TurnScope` (+ `session`, `turn`, `fence`), `Fence(epoch, generation)`, `Principal(id)`, `System(reason)`, `Group(id)`, `BoundSecrets(mapping, profile_home)`, `LOCAL_TENANT`, `LOCAL_OWNER`, `ScopeSwitchRefused`. Values only; bind them with `home.push(scope=...)`. |
| `paths` | `expand_vars(text, environ)`, `expand_user(text, environ)` (over the mapping you pass, never `os.environ`), `apply_pardir(spelled, cwd=None)` (`..` as the OS applies it), `contains(root, path)` (lexical), `is_within(path, root, *, resolve=True)` (the one containment rule). `WinPath.parse(raw)`: `.kind` (`WinKind`), `.to_windows()`, `.to_wsl()`, `.to_msys()` (None where undefined); `from_wsl(p)`, `from_msys(p)`. `TaskHome(path).expand(text)` (one meaning of `~`); `parse_cwd(value, home) -> Placeholder.LAUNCH | Absolute(path)`, `effective_cwd(cwd, launch)`. |
| `fs` | `read_json(path)` / `read_state(path, parse)` return the value, `MISSING` or `Corrupt(raw, reason)` (BOM, CRLF and torn files decided once); `decode_text(raw)`, `read_text_tolerant(path)`. `atomic_write(path, data, *, mode=None)`, `write_json(path, value)`, `write_secret(path, data)` (0600 from creation, never through a link), `fsync_dir(path)`. `FileLock(lock_path, *, timeout=15)` / `FileLock.beside(path)`: kernel lock, context manager, reentrant per thread, `LockTimeout`. `update_json(path, change, *, default)`: locked read-modify-write that refuses a corrupt file (`CorruptFile`). |
| `proc` | `ProcessId(pid, start_ticks, boot_id, pidns)` from `ProcessId.current()`, `.read(pid)`, `.parse(json)`, `.to_json()`. `verdict(recorded)` / `same(recorded, live, here)` -> `Verdict.SAME/OTHER/UNKNOWN` (missing evidence is never `SAME`); `pid_alive(id)`, `send_signal(id, sig)` act only on `SAME`; `record_live(verdict, age, ceiling)`. `acquire(path, *, timeout=15) -> Lease \| Held` (a falsy `Held` carries the holder's `LeaseRecord`); `Lease.token`, `Lease.release()` (or `with`); `fence(path, token)` raises `Superseded` for a stale holder's write. `lease_holder(path, *, timeout) -> Held \| None` (who holds a lease, probed under the publish lock; takes nothing, writes nothing); `probe_held(lock) -> bool` (a shared probe of an existing lock file). |
| `liveness` | `gateway(home_path) -> Running \| None`: the one answer to "is this home's gateway running": `main`'s flock on `gateway.lock` (pid from `gateway.pid`/`gateway_state.json`, `by_main=True`) or this build's lease (`proc.lease_holder`, owner `ProcessId`). Takes no lock exclusively, writes no file. `Running(pid, owner, by_main)`. |
| `media_delivery` | `Policy.parse(gateway, environ)` reads the profile’s outbound media settings. `policy.resolve(raw, home)` returns a regular file safe to send or `None`. |
| `image_bytes` | `sniff(data) -> str \| None`: the image type a picture's first bytes declare (PNG, JPEG, GIF, BMP, WebP, TIFF, AVIF, HEIC), never its name. The vision tools and the gateway's linked-picture downloads read it. |
| `clock` | `zone(name=None)` (the configured IANA zone, else the host's real zone; `UnknownZone`), `zone_or_host(name) -> (zone, valid)`, `host_zone()`, `named_zone(name)`; `now(where=None)` (aware). `Instant(epoch)`: `.now()`, `.of(aware_dt)`, `.at(zone)`, `+ seconds`, `a - b`. `parse_instant(value, where)` (a naive timestamp is wall time in *where*), `wall_instant(naive, where)`, `wall_on(day, at, where)`. `deadline_clock()` (counts suspend), `safe_strftime(dt, fmt)`. |
| `scalars` | `parse_bool(v, default=False)`, `parse_int(v, default, *, lo=None, hi=None)`, `parse_float(v, default, *, lo=None, hi=None)`, `parse_duration(text, *, unit="s")`; `TRUE_WORDS`, `FALSE_WORDS`. One truth table for config, env and CLI values. |
| `log` | `setup(home, files, formatter, *, root_level=INFO, opener=rotating_file) -> Path` (first call names the process home; later calls add files or homes), `log_files(mode=None, *, level, max_bytes, backups) -> tuple[LogFile, ...]`, `serve(homes)`, `release(home)` (before deleting a home), `flush(timeout=None)`, `shutdown()`, `is_set_up(home=None)`; `set_session_context(id)` / `clear_session_context()`; `verbose(formatter)`, `redact_stdio(redact)`, `safe_stderr()`; `FORMAT`, `COMPONENT_PREFIXES`. A record goes to the files of the home bound where it was emitted, else the process home's. |
| `owner` | `Background(name, *, on_end=None)`: the one owner of threads and tasks. `.thread(name, fn, *args) -> Job` runs `fn(stop, *args)` (a `Stop`: `.stopped`, `.wait(t)`) on a daemon thread in a copy of the caller's context; `.task(name, coro) -> Job` on the running loop, held strongly; `.call(key, fn, timeout) -> T \| TIMED_OUT` (at most one stuck thread per key); `.close(timeout) -> tuple[Report, ...]`, `await .aclose(timeout)`: refuses new work (`Closed`), stops and cancels every job, one deadline. `Job.outcome() -> Ended \| None`, `.wait(t)`, `.cancel()`; `Ended = Returned(value) \| Raised(error) \| Cancelled() \| StillRunning(waited)`. A raised job is logged once; siblings go on. Every `threading.Thread(`/`create_task(` elsewhere is counted by `scripts/lint/slop.py`. |
| `platform` | `os_family()`, `is_wsl()`, `is_container()`, `container_in(environ, exists, read)`, `is_termux(environ=None)`, `machine_name()`, `process_arch()`, `native_arch()`, `interactive_session()`, `windows_session_id()`. `which(name, search=None, *, cwd=None)` (never the cwd unless PATH lists it), `Search.parse(path, pathext)`, `Search.for_child(environ)`, `find(name, search, cwd, is_executable)`, `is_executable_file(path)`, `system_tool(name)`. |
| `i18n` | `Strings(language, home=None)`: `strings(key, **fields)` (the text in the language, `str.format`ted; the key itself when no catalog has it), `.get(key)`; `Strings.for_profile(home, config, environ)` in `profile_language(home, configured, environ)` (`HERMES_LANGUAGE` when set, one without a catalog reading English; else `display.language`, else English); `language_id(value, home)` (a code, alias or regional tag to the catalog it names). Catalogs: the repository's `locales/<lang>.yaml` under `<home>/locales/<lang>.yaml`, read once each. |
| `profiles` | **`clone`** accepts `CloneRequest(source, launch, mode=CloneMode.CLONE \| CLONE_ALL, keep_channels, isolated_auth, recover_incomplete, copy_logins, sync_imports, soul, seeded_souls)`. `prepare(request) -> Prepared` reads the source and records both directory identities. `build(staging, prepared) -> bool` fills a `ProfileStore.create` staging directory and returns whether the launch profile supplied its `.env`. A changed source raises `CloneRefused(Refusal.SOURCE_CHANGED, source)` before publication. `copy_logins` is the caller’s filter for reusable credentials. `Prepared.channels_left()`; `PROFILE_DIRS`, `PLACEHOLDER_ENV` (what every created profile starts with). **`channels`** exports `platform_of(key, running)`, `is_channel_key(name)`, `strip_env(raw, running)`, `running(tree, env)`, `config_paths(tree)`, `configured(tree, env_raw, env)`, `state_entries(home)`, `PLATFORMS`, `GATEWAY`. |
| `proxy` | `first(environ) -> str` (the first of `KEYS`: HTTPS_PROXY, HTTP_PROXY, ALL_PROXY, either case), `normalize(url)` (`socks://` -> `socks5://`, bare `host:port` -> `http://`), `bypassed(hosts, environ) -> bool` (`NO_PROXY`/`no_proxy`: `*`, exact, domain suffix in `x`/`.x`/`*.x`, IP literal, CIDR, optional `:port`, as `main`'s `agent/proxy_bypass.py`), `matches(entry, host, port)`, `host_port(value)`, `entries(environ)`. |
| `background` | A background process as a value, declared here so every surface names it without importing the tools (added by the product lead, `plans/product.md` §5): `Process(id: ProcId, command, cwd, backend, pty, started_by: StartedBy, started_at, notify, heartbeat_s, persist, state, output: Output, watch: Watch)`; `ProcessState = Running \| Exited(code) \| Signalled(signal, code, stopped_by) \| Lost(cause)`, `Finished` the last three; `main`'s words from a state: `exit_code`, `completion_reason`, `termination_source`; `ended(code, at)`, `from_receipt(...)`. The tools' registry (`hermes.tools.exec.processes`) produces it. |
| `delegation` | A delegate_task call as a value, declared here so every surface names it without importing the agent (product lead, `plans/product.md` §6): `Delegation(id, parent: SessionId, mode: sync\|background, started_at, children: Child[])`, `Child(index, goal, subagent, session, model, state)`; `ChildState = Queued \| Running(since, activity, tools) \| Succeeded(summary) \| Failed(error) \| Interrupted(summary) \| TimedOut(error)` (each end with `at`, `duration_s`); `finished(status, summary, error, at, duration_s)` from `main`'s result entry. Produced by `hermes.agent.delegation.tree`. |
| `skins` | The terminal's looks as data (`main`'s `hermes_cli/skin_engine.py`): `Skin(name, description, colors, light_colors, dark_colors, spinner, branding, tool_prefix, tool_emojis, banner_logo, banner_hero)`, `load(name, home)` (the profile's `skins/<name>.yaml`, else the built-in, else `default`), `builtin_order()`. |
| `offered` | The skill commands a server last offered and what `/reload skills` found against them (`main`'s `_last_interactive_skill_commands_by_key` + `diff_command_snapshots`): `Offered()` (one per server, on `Services.skills_offered`): `offer(scope, {name: description})` when a surface lists its commands, `rescan(scope, view) -> SkillsReloaded(added, removed, total)` (each item `(name, description)`; a first look finds no change). `Scope = (platform, project skill folders)`; `hermes.slash.skills.view(settings, platform)` builds both. Added by slash. |
| `estop` | The emergency stop (`hermes pause`): `Estop(home, root)` / `Estop.of(home)`: `paused()` (fail safe: any file, or a stat error, is paused), `state() -> Paused(reason, engaged_at) \| None`, `engage(reason)`, `lift()`, `sentinel`; `paused_reply(estop)` (a held turn's answer); `Gate(estop, component, log).held()` (a dispatcher's check, logged once per engagement). Added by services-misc for cron, gateway and kanban. |

## Types: the vocabulary every package uses

The compiler (`ty check src`) should reject a mixed-up id, a millisecond count passed as seconds, a credential
reaching a log line, and an unhandled variant. Each meaning below has one type, made by one function that checks it.
Brands are `NewType`s: free at run time and accepted wherever their base type is, so a package adopts them one
signature at a time. Calling a brand directly (`SessionId(x)`) skips the check; outside `hermes.core` and the row
readers of `hermes.store` it is counted by `scripts/lint/py_types.py` (`brand_call`), whose counts may only go down.

| Type (module) | Made by | Prevents |
|---|---|---|
| `SessionId`, `MessageUid`, `TurnId` (`ids`) | `session_id(text)`, `message_uid(text)`, `turn_id(text)`; `new_session_id(now)`, `new_local_session_id()`; `stored_session_id(text)` (an id `main` or a client already stored: printable, any form; for lookups, never for minting or file names) | one id passed for another; an id holding `/`, `..`, whitespace or a control character reaching a file name or a log line |
| `MessageId` (`ids`) | `message_id(n)` | a row id that is a bool, zero or negative |
| `ToolCallId` (`ids`) | `tool_call_id(text)` | a call id confused with a session or message id; an empty id pairing every result |
| `ProviderId`, `ModelId` (`ids`) | `endpoint.provider_id(text)` (folds aliases), `model_id(text)` | `"OpenRouter "` and `openrouter` as two providers; a provider name sent as a model |
| `JobId`, `TaskId` (`ids`) | `job_id(text)`, `task_id(text)`; `new_job_id()`, `new_task_id()` | a cron job id where a kanban task id is expected |
| `ProfileId` (`home`) | `ProfileId.parse(text)` | (existing) a profile name that is not canonical |
| `Seconds`, `Millis` (`units`) | `seconds(x)`, `millis(x)`; `to_millis`, `to_seconds` | seconds and milliseconds mixed: only the conversions cross |
| `EpochSeconds`, `EpochMillis` (`units`) | `epoch_seconds(x)` (refuses 1970..2103 overflow: a millisecond value), `epoch_millis(x)` | a JavaScript millisecond stamp stored as seconds (the year 57,000) |
| `ByteCount` (`units`) | `byte_count(n)` | a size confused with a count of characters or items |
| `Instant` (`clock`) | `Instant.now()`, `.of(aware)`, `parse_instant`, `from_epoch_millis` | `instant + 5` (5 what?): only `Seconds` add or subtract |
| `Secret` (`secret`) | `Secret(text)`; `reveal()` is the only way out | a key in `repr`, `str`, an f-string (any spec), `%s`, a log record, an exception, a pickle, `json.dumps`, `vars()` |
| `JsonValue`, `JsonObject`, `JsonArray`, `JsonMapping` (`json`) | `parse_json(text)`, `parse_object(text)`, `to_json(x)`; narrow with `as_object`, `as_str`, `as_int`, ... | `Any` for opaque data, `.get()` chains that guess; NaN written as JSON |
| `HomePath` (`layout`) | `home_path(home, *parts)` and the named paths (`state_db(home)`, `config_yaml(home)`, `config_backups(home)`, ...) | a user-typed path where Hermes' own file is meant; a part with `..` escaping the home |
| `EnvVar[T]` (`environ`) | `EnvVar(name, parse)`; `read(environ, var) -> T \| None` | `os.environ.get` with a different truth table at each reader |
| `AgentSection`, `ModelSection`, ... (`config.views`, generated) | `config.view(AgentSection)` on a loaded `Config`; `.problems`, `.unknown`, `.to_tree()` | `config.get("a.b")` and `dict(config.get("x") or {})` chains, each with its own idea of a wrong-typed value; a key in `config.yaml` read under a name the schema does not have; `model.api_key` as text |

Cost (measured, load 20): importing `ids`, `units`, `secret`, `json`, `layout` costs 0.17-0.32 ms each and none of
them imports `dataclasses` (which `--version` never loads); a brand call is 17 ns, a checking function 100-230 ns,
`home_path` 0.9 us. So: brands everywhere, checking functions at each boundary (CLI argument, wire payload, file
read), never inside a per-token or per-row loop; rows a store reads are branded without a second check.

Variants are tagged unions, matched exhaustively. Each variant is a frozen class with a `kind` literal; the union is
a `type` alias; a `match` ends in `assert_never`, so adding a variant is a type error at every match that forgot it:

```python
@dataclass(frozen=True, slots=True)
class Found:
    value: JsonValue
    kind: Literal["found"] = "found"

@dataclass(frozen=True, slots=True)
class Missing:
    kind: Literal["missing"] = "missing"

@dataclass(frozen=True, slots=True)
class Corrupt:
    raw: bytes
    reason: str
    kind: Literal["corrupt"] = "corrupt"

type Read = Found | Missing | Corrupt

def describe(read: Read) -> str:
    match read:
        case Found(value=value):
            return f"ok: {value!r}"
        case Missing():
            return "not there"
        case Corrupt(reason=reason):
            return f"unreadable: {reason}"
        case _:
            assert_never(read)  # ty: "type-assertion-failure" here when a variant is not handled
```

Persisted states are `StrEnum`s with a transition table; no dataclass carries three or more optional fields that
are really variants (`optional_bag` in the ratchet counts them).

Owned by the `kernel-config` lead: `config`, `endpoint`, `text`, `redact`.

The old modules (`hermes_constants`, `hermes_scope`, `hermes_time`, `hermes_logging`,
`process_identity`, `hermes_platform`) are facades that delegate here, kept until every caller
has moved; new code imports `hermes.core`.

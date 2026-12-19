# Plugin API 1 reference (1.6)

API 1.6 (declare `api = "1.6"`) adds what the ports of `main`'s official plugins need:

- **Delegation backends** (`[[backend]] family = "delegation"`, `hermes_plugin.delegation`): `delegation.backend`
  picks one; `factory(plugin) -> DelegationBackend` with `task_parameters(config)` (per-task JSON Schema properties
  merged into `delegate_task`), `description(config)` and `route_task(task: TaskRequest, config: DelegationConfig)
  -> Route` (raise `RouteRefused` to refuse one task). A session routes on the backend its schema was built from;
  a backend that is missing or cannot run fails closed. `Route` fields mean what the `delegation.*` keys mean;
  `profile` runs the child as that Hermes profile.
- **`[[backend]]` keys** checked per family: `summary`, `check` (`check(plugin) -> str | None`, 2 s), `doctor`,
  `setup`, `route_keys`.
- **Browser pages** (`[[backend]] family = "browser_page"`, `hermes_plugin.browser`): `factory(plugin) ->
  PageBackend` with `has_page(session_id) -> bool` and `evaluate(session_id, expression, *, secret)`; while a plugin
  browser holds the conversation's page, `browser_vault` inspects and fills it there instead of over CDP, and a fill
  stays on the page whose origin it checked. Hermes wraps every secret script and words every failure on that path
  itself. **`ToolCall.redact(text)`** masks secrets and every value the vault filled in the conversation.
- **`plugin.check_url(url, *, private_ok=True) -> UrlVerdict(url, refusal)`**: the browser tools' floors (a
  credential in the URL, cloud metadata, a private address unless `private_ok`, `security.website_blocklist`) and
  their words (`UrlRefusal(message, host, rule, source)`); `url` normalised as the browser requests it.
- **`plugin.complete(..., temperature=, images=)`**: pictures as `(mime, bytes)`; `timeout` and `temperature` are
  the plugin's defaults under `auxiliary.<task>`; **`[[task]] inherit`** (one of Hermes' side tasks, `vision`, ...)
  takes that task's `timeout` and `temperature` where the plugin's task sets none (never its route).
- **Terminal backends** (`[[backend]] family = "terminal"`, `hermes_plugin.terminal`): `terminal.backend` picks one;
  `factory(setup: TerminalSetup, plugin) -> Backend`, one per conversation, closed with it. `setup.host_shell(wrap)`
  is Hermes' local shell with each command line passed through `wrap(argv, cwd)` (a sandbox is the argv prefix);
  `check` hides the terminal when the backend cannot run, `doctor` gives `hermes doctor` its `DoctorRow`s, `setup`
  lines follow the pick in `hermes setup`. **`PromptFacts.terminal_backend`**, **`terminal_home_mode`** for the
  backend's note to the model. A background `Job`'s `poll()` answers `EXIT_UNSEEN` (an `ExitUnseen`) when its
  process ended but the exit status cannot be had (its sandbox stopped under it): never a made-up exit code.
- **`plugin.backends`**: `list(family)`, `selected(family)`, `select(family, name, *, session_id, apply_now)`,
  `section(family)`, `config(name)` and `update_config(name, change)` for the plugin's own backends' blocks
  (comment-preserving; refused on a managed install).
- **`plugin.models`** (`providers()`, `models(provider)`, `efforts(provider, model)`, `known(provider)`),
  **`plugin.profiles()`**, **`plugin.redact_value(value)`** (masks credential-named keys as `hermes config show`).
- **Settings**: `strict` (a bad stored value raises `SettingError` when read), `config` (a fallback location in
  config.yaml), `env_first`. **`plugin.cache_dir(kind)`**, **`plugin.state`** (what `setup` returned),
  **`ToolCall.surface`**, **`SessionFacts.cron_job`**.
- **`plugin.python_child() -> ChildPython(argv, environ)`**: Hermes' interpreter and the environment its children
  get (no provider credentials, the profile's `HERMES_HOME`) with the plugin's `[plugin] python` packages
  importable, for a helper the plugin starts and stops itself (a bot, a server).
  **`CliContext.install_program(name) -> Path`** installs a program Hermes provisions (`chromium`, ...) from a
  setup command the person ran.
- **Model provider accounts** (`[[provider]]`): `names` (other spellings of the id), `status` and `sign_out`
  (`hermes auth status|logout|disconnect` and the desktop's account card print and do what the plugin says),
  `SignIn.redirect` (a loopback browser sign-in with main's paste fallback), `Credential.id`, `plugin.root_home`.
- **`CommandCall.surface`** and **`CommandCall.ask_choice(title, choices)`** (None where nothing can ask: answer
  with text then); **`CliContext.ui`** (`choose`, `checklist`, `ask`, `confirm`; None without a terminal).
- **`plugin.sessions.silent_runs(limit=)`**: the scheduled and webhook runs whose final reply was a silence marker,
  by Hermes' own rule (the mobile app connector's `/sessions/silent`).

API 1.5 adds HTTP routes on the gateway's listener: `[[http]]` rows served at `/api/plugins/<id><path>`, where
`main`'s dashboard served a plugin's REST routes (the mobile apps call them there). Hermes checks the caller's
session token (`X-Hermes-Session-Token` or `Authorization: Bearer`: the gateway's API_SERVER_KEY, the named
profile's own API_SERVER_KEY for its own routes, or HERMES_DASHBOARD_SESSION_TOKEN when set) before the handler
runs, and picks the profile from `?profile=` or a `/p/<profile>/` prefix (the launch profile when none is named).
The handler runs in a worker thread under `plugins.hook_callback_timeout`. The listener runs only when a served
profile has API_SERVER_KEY; without it the gateway logs which plugin's routes nothing serves. Declare
`api = "1.5"` to use it; the types are in `hermes_plugin.http`.

API 1.4 adds `plugin.home`, the profile's directory, for a plugin whose job is the profile itself (the bundled
disk-cleanup finds and removes what sessions left there). Declare `api = "1.4"` to use it. Hermes' own files
in the profile are not the plugin's to write.

API 1.3 adds a notification after a skill review writes both reports. Declare `api = "1.3"`
and register a `[[hook]]` with `event = "curator.end"` to receive it. This is the typed
equivalent of the original `post_curator_run` hook. The three paths are strings inside
the selected profile's `logs/curator` directory. The flag `dry_run` identifies previews.
A failed report write sends no notification. The observer cannot change the review.

API 1.2 adds `prepare_messages = "module:function"` to a `[[provider]]` with `wire = "chat"`.
Declare `api = "1.2"` to use it. The function takes a list of chat message dictionaries and
returns a list of chat message dictionaries. It receives a copy of the messages after private
fields have been removed and before any system role conversion. It runs once per HTTP attempt,
so keep it deterministic and free of side effects. A failed preparation stops the request.
Select this provider explicitly to use it with its declared endpoint.

Added in 1.1 (declare `api = "1.1"` to use them): `[[provider]] transport`, `sign_in`, `refresh` and their keys;
`[plugin] auth` with `plugin.auth_state`/`set_auth_state`; `hermes_plugin.provider`.

`plugin.toml` is TOML. Top-level keys (`events`) come before the first `[table]`. Unknown keys are errors.
Paths are relative to the plugin directory and may not leave it. `module:function` names code relative to the
plugin directory (`tools.music:play` is `tools/music.py`'s `play`).

## `[plugin]`

| Key | Type | |
|---|---|---|
| `id` | string, required | `[a-z0-9][a-z0-9_-]{0,63}`; the installed directory's name |
| `name`, `version` | string, required | shown to users |
| `api` | `1` or `"1.N"`, required | the plugin API version the plugin needs |
| `description`, `author`, `license`, `homepage` | string | |
| `tags` | list of strings | |
| `setup` | `module:function` | `setup(plugin)`, once per profile per process, before first use; (1.6) what it returns is `plugin.state` |
| `python` | list of exact pins | `"httpx==0.28.1"` (extras and markers allowed); the environment must satisfy them at enable |
| `secrets` | list of names or `{name, description, url, required}` | read with `plugin.secret(name)` |
| `auth` (1.1) | list of names | sign-in state the plugin keeps in Hermes' credential store (`auth.json` `providers.<name>`); read and replace it with `plugin.auth_state(name)` / `plugin.set_auth_state(name, state)`; a name of Hermes' own providers is refused |
| `skills` | path | a folder of skills (`<name>/SKILL.md`) |

With `id = "trail"` and `skills = "skills"`, a skill named `map` in
`skills/map/SKILL.md` appears as `trail:map` while the plugin is enabled.
Use an ASCII skill name containing letters, digits, hyphens or underscores.
The catalog reads the manifest and skill files without importing plugin code.
The existing `map` skill in a user’s profile keeps its own name.

Plugin skills appear under `plugin` in the skill catalog. Call
`skill_view(name="trail:map")` to read the instructions, or add
`file_path="references/trail.md"` to read a supporting file in that skill’s
folder. Users can disable an individual skill without disabling the plugin.
Files stay in the plugin package and are read-only in the skills editor.

`events = ["name", ...]` (top level): the events `plugin.emit` may send (`[a-z][a-z0-9_]*` dotted).

## `[settings.<key>]`

`type` (`string`, `integer`, `number`, `boolean`, `list`, `secret`), `default`, `label`, `description`,
`choices`, `env` (a variable used when the user set nothing). Stored in `config.yaml` at
`plugins.entries.<id>.settings.<key>`; a `secret` setting in `.env` (under `env`, else
`HERMES_PLUGIN_<ID>_<KEY>`).

## Contributions (arrays of tables)

| Table | Keys | Code |
|---|---|---|
| `[[tool]]` | `name` (`[A-Za-z0-9_-]{1,64}`), `description`, `parameters` (JSON Schema table with `type = "object"`, or a `.json` path), `handler`; `toolset` (default the plugin id), `emoji`, `available`, `parallel_safe`, `max_result_chars` | `handler(args, call: ToolCall)`; `available(plugin) -> bool` |
| `[[hook]]` | `event` (see Hooks), `handler` | `handler(event, plugin)` |
| `[[prompt]]` | `id`; exactly one of `text`, `handler` | `handler(facts: PromptFacts, plugin) -> str` |
| `[[command]]` | `name` (`[a-z0-9][a-z0-9_-]{0,31}`), `description`, `handler`; `args`, `aliases` | `handler(call: CommandCall) -> str` |
| `[[cli]]` | `name`, `help`, `handler`; `description`, `arguments` | `arguments(parser: argparse.ArgumentParser)`; `handler(args, ctx: CliContext) -> int` |
| `[[platform]]` | `name`, `label`, `factory`; `env` (variables that turn it on); (1.6) `enabled` (the plugin turns it on itself), `home_env` (its home-channel variable), `home` (the home when nothing sets one) | `factory(setup: PlatformSetup) -> Adapter`; `enabled(plugin) -> bool` (only `True` turns it on; asked when config.yaml has no `enabled` for it and no `env` variable is set; 2 s) |
| `[[provider]]` | `id`, `label`; either `wire` (`chat`, `anthropic`, `responses`) + `base_url` (https, or http on this machine) + `key_env`, or (1.1) `transport`; `models`, `default_model`, `aux_model`, `context_window`; (1.1) `env` (variables a program the transport starts may see), `sign_in`, `refresh`; (1.6) `names` (other spellings of the id, read in `model.provider` and `hermes auth`; a name Hermes already reads as a provider is refused), `status`, `sign_out`, a transport's `base_url` and `base_url_env` (the endpoint it reaches, as `call.base_url`; stored keys bind to it), `keys` (API key variables, first wins; with a transport the key Hermes picks, a `hermes auth add <id>` row or the first variable set, arrives as `call.credential` of kind `api_key`, and `hermes auth add` asks for a key unless the provider has `sign_in`), `check_key` (`check_key(key, plugin) -> KeyCheck(ok, lines)`: `hermes setup` / `hermes model` run it on the key the person gives; `ok` False chooses nothing), `account` (the `Credential.extra` field naming the account signed in to: a new sign-in to the same account replaces the profile's own row for it), `efforts` (`{"<model>" = [levels]}`: the levels `hermes model` offers for that model, from minimal, low, medium, high, xhigh, max, ultra; an empty list skips the step; an unlisted model gets the whole ladder). Chat providers can also set `prepare_messages` (1.2). A provider-only plugin is on while installed. | `transport(call: ProviderCall) -> Iterable[chat.completion.chunk dict]`; `sign_in(ui: SignIn) -> Credential`; `refresh(credential, plugin) -> Credential`. Chat preparation uses `prepare_messages(messages) -> list[dict]` |
| `[[backend]]` | `family` (`web_search`, `image`, `speech`, `memory`; 1.6: `delegation`, `terminal`, `browser_page`), `name`, `label`, `factory`; (1.6) `summary`, `check`, `doctor`, `setup`, `route_keys` as the family reads them | `factory(plugin) -> object` (terminal: `factory(setup, plugin) -> Backend`); `check(plugin) -> str or None`; `doctor(plugin) -> list[DoctorRow]` |
| `[[mcp]]` | `name`; `command` + `args`, or `url`; `env` (secret names passed to it) | none |
| `[[rpc]]` | `method` (dotted lowercase), `handler` | `handler(params, call: RpcCall) -> JSON` |
| `[[http]]` (1.5) | `method` (GET, POST, PUT, PATCH, DELETE), `path` (`/devices/{device_id}`: `{name}` is one segment), `handler` | `handler(request: HttpRequest) -> HttpResponse or JSON`; raise `HttpError(status, detail)` |
| `[[env]]` | `names` (variables), `handler` | `handler(session_id, plugin) -> {name: str or None}` |
| `[[task]]` | `name`, `label`; `description`; (1.6) `inherit` (one of Hermes' side tasks) | `plugin.complete(name, ...)` |
| `[[page]]` | `surface` (`dashboard`, `desktop`), `entry` (an ES module), `label`; `icon` | |

Names of tools, commands, CLI commands and platforms may not be a built-in's or another plugin's: a clash is
not offered (and `hermes plugins doctor` says so).

## `hermes_plugin`

| Name | |
|---|---|
| `Plugin` | the handle: `id`, `version`, `root`, `profile`, `profiles()` (1.6: names and the active one), `data_dir`, `home` (1.4), (1.6) `root_home` (the root profile's directory), `settings`, `log`, `sessions`, (1.6) `cron` (`ensure(name, *, prompt, schedule, repeat, deliver, toolsets) -> job id`: the job named exactly *name*, created as `hermes cron add` creates one when none is; two or more with that name raise `PluginError`; `scheduling_allowed()`: `cron.allow_agent_scheduling`), `secret(name)`, `set_setting(key, value)`, `emit(session_id, event, payload) -> bool`, `complete(task, system, user, *, json, max_tokens, timeout, temperature, images) -> Completion`, (1.6) `check_url(url, *, private_ok) -> UrlVerdict`, `redact(text)`, `program(name) -> Path or None` (`chromium`: the browser Hermes' browser tool launches; a pinned path that is not a browser raises `PluginError`), (1.6) `python_child() -> ChildPython`, `on_close(fn)` |
| `ToolCall` | `name`, `plugin`, `session_id`, `call_id`, `cwd`, `platform`, `progress(text)`; (1.6) `surface`, `redact(text)` |
| `UrlVerdict`, `UrlRefusal` | (1.6) `check_url`'s answer: `url`, `refusal` (`message`, `host`, `rule`, `source`) or None |
| `CommandCall` | `name`, `args`, `plugin`, `session_id`, `platform` |
| `RpcCall` | `method`, `plugin`, `session_id`, `client` |
| `CliContext` | `plugin`, `hermes` (argv that runs this Hermes for this profile), `environ`, `home`, `new_worktree(cwd) -> Path` when the launcher supports isolated checkouts; (1.6) `ui`, `install_program(name) -> Path` |
| `PromptFacts` | `session_id`, `platform`, `source`, `client`, `cwd`, `model` |
| `Sessions` | `get(id) -> SessionFacts`, `lineage(id)`, `delegator(id)`, `resolve(name_or_id)`, `latest(sources, *, workspace=None)` to restrict a search to one Git checkout or folder; (1.6) `record(source, title, text) -> id` files a delivery the plugin made as a stored conversation of one assistant row (`source`: `cron` or one of the plugin's platform names), (1.6) `silent_runs(*, limit=1000) -> ids or None` |
| `SessionFacts` | `id`, `source`, `title`, `cwd`, `parent`, `delegated`, `client`, `started_at` |
| `Completion` | `text`, `model`, `data` (the JSON object when `json=True` and the answer is one) |
| `PluginError`, `ToolError`, `RpcError`, `NoModel` | what handlers raise / what `complete` raises |
| `Manifest`, `load_manifest(dir)`, `parse_manifest(text)`, `ManifestError(problems)`, `Problem(where, message)` | the manifest, parsed |
| `API_VERSION`, `ApiVersion` | `ApiVersion(1, 2)`; `API_VERSION.loads(wanted)` |

## `hermes_plugin.provider` (1.1)

| Name | |
|---|---|
| `ProviderCall` | `provider`, `model`, `messages`, `tools` (chat-completions shape; assistant rows carry the `reasoning_details` your earlier replies streamed), `plugin`, `session_id`, `purpose` (`main`, `auxiliary`), `task`, `max_tokens`, `temperature`, `reasoning` (`Reasoning(enabled, effort)` or None), `response_format`, `cache_ttl`, `timeout` (read timeout, s), `credential` (the stored `Credential` the request uses, or None), `environ` (for programs you start), `cancelled()` |
| `ProviderError(message, *, reason, retryable, fallback, status, retry_after, as_is)` | a failure in Hermes' words (`REASONS`); `fallback=False` keeps Hermes from trying the user's next provider; (1.6) `as_is=True`: the message already names the status and the fix, so it is shown as written (1,000 characters) |
| `Credential(kind, secret, label, expires_at, extra, id)` | a stored sign-in; Hermes keeps it as a pool row of the provider (in the previous Hermes' shape: `extra` at the top level, `expires_at_ms`; a key named like one of Hermes' row fields is not kept), refreshes it with your `refresh` once (under the store's lock) within 120 s of `expires_at`; (1.6) `id` is the stored row's id |
| `SignIn` | `show(text)`, `open(url)`, `ask(prompt, *, secret=False)`: what a sign-in may do with the person; (1.6) `plugin` (the plugin's handle for the profile signing in); `redirect(authorize, *, callback, port, timeout, label) -> query`: a browser sign-in coming back to a loopback listener on 127.0.0.1 (`authorize(redirect_uri)` returns the address to open); over SSH or without a graphical browser the person pastes the address the browser ended on |
| `ProviderStatus(logged_in, label, lines)` | (1.6) `status(credentials, plugin)`'s answer: `hermes auth status` prints `lines`; the desktop's account card shows `logged_in` |
| `SignedOut(removed, message)` | (1.6) `sign_out(credentials, plugin, *, revoke, account)`'s answer: the ids of the stored credentials Hermes removes and the words printed; `revoke` is true for `hermes auth disconnect` and the desktop's Disconnect, `account` is `--sub` |

Hermes folds the chunks as it folds any chat-completions stream. A transport that raises, yields something
other than a dict, sends nothing for `timeout` seconds or cannot be imported ends that one request with a
classified error; an interrupt sets `cancelled()` and the request stops at once.

## `hermes_plugin.memory`

A memory backend adds recall, tools and optional retention to the built-in stores. Enable the plugin with
`hermes plugins enable local-notes`, then select its backend with `hermes memory setup notebook`.
`hermes memory status` checks availability. `hermes memory off` leaves the files and provider settings intact.

```toml
[plugin]
id = "local-notes"
name = "Local notes"
api = 1
version = "1.0.0"

[[backend]]
family = "memory"
name = "notebook"
label = "Notebook"
factory = "notes:open_notes"
```

In `notes.py`, return a fresh provider for every call. This example recalls a short note written to
`plugin-data/local-notes/note.txt` under the selected profile.

```python
from hermes_plugin.memory import MemoryProvider


def open_notes(plugin):
    class Notes(MemoryProvider):
        name = "notebook"

        def prefetch(self, query, *, session_id=""):
            path = plugin.data_dir / "note.txt"
            return path.read_text(encoding="utf-8") if path.is_file() else ""

    return Notes()
```

Hermes calls `configure(settings)` with a copy of `memory.notebook`, then `is_available()`. The status and doctor
commands close the probe after this step. For a conversation, `initialize(session_id, **kwargs)` receives
`platform`, `cwd` and `model`. Use `plugin.secret` for declared credentials. Keep all per-session data on the
instance. Return text from `system_prompt_block` or `prefetch` and declare tools with `tool_schemas`.
`sync_turn` and `queue_prefetch` run in the background. Routine silence markers suppress those writes and
`on_session_end`. A successful compaction also calls `on_session_end` for the old rows. Release resources in
`shutdown`, including when a probe or a failed session startup did not call `initialize`.

On profile creation or rename the selected, enabled memory backend receives
`on_profile_created(profile_name, hermes_home)` or `on_profile_renamed(old_name, new_name, hermes_home)`.
These callbacks use a short-lived instance after publication, with `configure` and `shutdown` but no session
or availability probe. The home argument is the new directory as a string. Use `plugin.secret` for that
profile’s declared keys. Keep callbacks brief and safe to retry. Failure leaves the profile in place.
Importing a profile does not send a creation event.

The default `on_pre_compress(messages)` offers optional text to retain in a summary. Only set
`pre_compress_checkpoint_api_version = 2` when every successful return means the supplied direct user and
assistant evidence has been durably saved. The hook may accept the keyword `require_checkpoint`. Raise if a
save fails. When the user requires a checkpoint, an unsupported, failed or timed-out save preserves the
uncompressed transcript. An empty summary string is valid after a successful save.

## `hermes_plugin.hooks`

| Event | Class (fields) | Rule |
|---|---|---|
| `session.start` | `SessionStart(session_id, platform, model, cwd, parent_id)` | notify |
| `session.end` | `SessionEnd(session_id, reason)`: once, when the conversation ends: `closed` (the terminal or a one-shot exits, a cron run, kanban task or subagent finishes, the server stops: for each open conversation that has a message), `reset` (`/new`), `deleted`. Never when Hermes only puts an idle conversation away from memory (`session.start` comes again, as in `main`, when it is opened for its next turn) | notify |
| `curator.end` | `CuratorEnd(run_dir, run_json_path, report_md_path, dry_run)` | notify |
| `turn.start` | `TurnStart(session_id, turn, message, platform, sender)` | contribute: return text |
| `turn.end` | `TurnEnd(session_id, turn, reply, reason, client, present, origin)`: (1.6) `client` the kind of client connection that sent the turn (`desktop`, `webapp`, `tui`, "" when Hermes started it); `present` every connected client as `Client(kind, idle_seconds, can_alert)` (the person's idle time there; whether it can alert them itself), None where Hermes cannot tell (the REPL, a one-shot run); `origin` what Hermes started the turn for (`delegation_result`, `process_notification`, "" otherwise) | notify |
| `model.request` | `ModelRequest(session_id, request_id, provider, model, purpose, messages, tools)` | notify |
| `model.response` | `ModelResponse(..., text, tool_calls, usage: Usage, duration_ms, error)` | notify |
| `tool.before` | `ToolBefore(session_id, call_id, name, args)` | gate: return `Block(reason)` or `Rewrite(args)` |
| `tool.after` | `ToolAfter(session_id, call_id, name, args, result, status, duration_ms)` | transform: return a string |
| `subagent.start` / `subagent.end` | `SubagentStart(session_id, child_id, goal)` / `SubagentEnd(session_id, child_id, outcome, summary)` | notify |
| `approval.request` / `approval.response` | `ApprovalRequest(session_id, request_id, command, description, keys)` / `ApprovalResponse(session_id, request_id, choice, decided_by)` | notify |
| `question.open` / `question.close` (1.6) | `QuestionOpen(session_id, question_id, kind, prompt, questions: tuple[Asked(id, question, choices, multi_select)], name, purpose, site, command)` / `QuestionClose(session_id, question_id, kind, outcome)`: every wait on a person, whichever surface shows it; `kind` `approval` (after `approval.request`; `question_id` is its `request_id`), `clarify`, `secret` (the variable `name`; the value never reaches a plugin; `purpose` `credential`, `one_time_code`, `save_login`, `save_login_password` or `sudo`, with the browser prompt's `site` host or the sudo password's `command`); `outcome` `answered`, `cancelled`, `timed_out`, `undelivered` | notify |
| `stream.start` (1.6) | `StreamStart(session_id)`: a model call whose reply is shown as it is written starts (not for a one-shot run) | notify |
| `tool.start` (1.6) | `ToolStart(session_id, call_id, name)`: a tool call starts, once every `tool.before`, hook script and approval let it run; observing only, it can neither stop nor change the call | notify |

## `hermes_plugin.platform`

The gateway's adapter contract, shared by Hermes' own platforms: `Adapter` (protocol: `caps`, `connect() ->
Identity`, `listen(sink)`, `render(text)`, `send(out) -> SendResult`, `draft`, `edit`, `delete`, `typing`,
`react`, `fetch`, `resolve`, `register`, `close`), `Inbound`, `Outbound`, `ChatRef`, `ChatType`, `Sender`,
`MediaRef` (with `Sticker`), `MediaKind`, `ReplyTarget`, `Button`, `OutFile`, `OutImage`, `OutPictures`, `OutApproval` (with `Choice`, `Decision`, `Resolution`), `ImageLinks`, `SendResult`, `Outcome`, `Wait`, `AdapterCaps`,
`Length`, `Settle`, `Identity`, `Sink`, `Fatal`, `Command`, `PlatformSetup(name, plugin, token, api_key,
home_channel, extra, secrets)` with `env(name)`. The rules an adapter keeps are in the module's docstring.

(1.6) `Outbound.origin`: `Origin(job_id, session_id="")` on a scheduled job's delivery (None on a reply in a
conversation); `session_id` is the run's own conversation when the message is its answer, "" for a notice about the
run (a failure). An adapter that keeps its own record of deliveries can link the run instead.

(1.6) `Outbound.native` is what a message is when it is more than text, one of `OutFile` (a file: build it as
`Outbound(target, native=OutFile(...))`; read it as `out.file`, as before), `OutImage` (a picture the reply links,
`OutFile.url` when downloaded), `OutPictures` (several pictures as one message, up to `AdapterCaps.pictures`;
`AdapterCaps.animations_alone`), or `OutApproval` (an approval card's parts and choices; `resolved` set when a
press settled it); a message is never two of them at once. (1.6) `MediaRef.sticker` (`Sticker`) on an inbound
sticker, `AdapterCaps.image_links` (`ImageLinks`).

## `hermes_plugin.browser` (1.6)

`PageBackend` (`has_page(session_id) -> bool`, `evaluate(session_id, expression, *, secret)`), `PageSessionId`.

## `hermes_plugin.testing`

`load(dir) -> LoadedPlugin` (`manifest`, `function(ref)`, `tool(name, args, plugin, **call)`, `command(...)`,
`rpc(...)`), `FakePlugin` (`for_manifest(manifest, data_dir, settings=...)`, records `emitted` and `images_sent`;
`refused_urls` answers `check_url`), `FakeSessions`.

## Limits Hermes applies

Import and `setup`: `plugins.load_timeout_seconds` (10 s). Hooks, prompt handlers, slash commands and RPC
methods: `plugins.hook_callback_timeout` (30 s). `available` checks: 2 s. Session environment: 2 s. Tools and
CLI commands: no deadline. A plugin with 3 calls stuck past their deadline is not called again until Hermes
restarts. Prompt sections are cut at 20,000 characters.

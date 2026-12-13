# Plan: gateway-types (helper of `gateway`, run 4 item 5: types at the gateway's boundaries)

Worktree `/home/dev/workspaces/_refs/wt2/gateway-types`, branch `rw/gateway-types` (from `rw/gateway` 01e0f2a0e9),
wrapper `/home/dev/workspaces/_refs/wt2/gateway-types.sh`, scratch `/home/dev/workspaces/_refs/tmp/gateway-types/`
(broken variants in `broken/`, shard runs in `shards/`). Brief `briefs/fresh/gateway-types-r4.md`.
No module moves, no behavior changes.

## Restated

The gateway takes three kinds of untyped input at its edges and today lets them travel inward as raw strings and
dicts: (1) platform credentials (bot tokens, app passwords, signing secrets) read from `config.yaml` blocks and the
profile's `.env`, held as `str` in `PlatformSettings` and passed down every adapter; (2) the platform's ids (chat,
thread, user, platform message), all `str`, which the runtime, router, ledger and egress mix freely (a message id
where a chat id belongs type-checks today); (3) config sections, parsed partly (`GatewaySettings.parse`) and partly
re-read as `Mapping[str, Any]` by whoever needs a key. For the user nothing changes on screen; what changes is what
can never happen: a token printed into `gateway.log`, `gateway_state.json`, a `Fatal` reason shown by `gateway
status`, or a traceback (a credential is a `Secret` until the one line that puts it on the wire or into the token
lock's hash); an id of one kind passed where another is wanted (a `NewType` per kind, made only by its checking
function, the kernel's `hermes.core.ids` pattern); a config key read past the parse. Must never: change a byte
on any platform's wire, break a plugin adapter built against the SDK (brands are `str` at run time), or change what
a config means. Hard: twenty adapters each with its own credential paths (variable, block key, both, minted at run
time); ids flow through the SDK's public contract, so the brands live in the SDK (`hermes_plugin`), which cannot
import `hermes.core`; the token must also stay out of exceptions built by HTTP clients from URLs (Telegram puts the
token in the path).

## References read

- `repos/pydantic/pydantic/types.py` (`_SecretBase`, `SecretStr`): a wrapper whose `str`/`repr` mask and whose value
  comes out by one named method (`get_secret_value`). Took: the single exit and the mask in every text form (the
  kernel's `hermes.core.secret.Secret` already does this). Rejected: pydantic's `__hash__` of the value (a
  fingerprint; the kernel refuses it) and equality by `==` (the kernel compares in constant time).
- `repos/pydantic-ai/pydantic_graph/pydantic_graph/id_types.py`: one module of `NewType` ids with a docstring per id;
  aliases where a separate brand is "a hassle". Took: the one-module layout and the per-id docstring. Rejected:
  aliases (`JoinID = NodeID`) for ids that mean different things, and minting without a check.
- `src/hermes/core/ids.py` (the kernel, our own): `NewType` per id plus one checking constructor each, `InvalidId`;
  `scripts/lint/py_types.py` counts a direct `SessionId(x)` outside the trusted packages. Took the same shape for the
  SDK's platform ids; their grammar is looser (platform ids are opaque: Slack `C0123`, Matrix `!room:server`, email
  addresses, phone numbers with `+`, Telegram negative integers), so the check is "printable text, non-empty,
  bounded", not the kernel's path-safe token.

## Slices (in order, each its own commit)

1. Credentials as `Secret`. `PlatformSettings.token`/`.api_key: Secret | None`; `PlatformSettings.secret(variable,
   key=None)` for any other credential (variable from the profile's environment, else the block key);
   `PlatformSettings.env(name)` refuses a credential-named variable (`config.is_credential`: `_TOKEN`, `_SECRET`,
   `_PASSWORD`, `_KEY`; the redactor's own rule costs 18 ms of boot to import) so the rule is a check; `secrets`/`extra` out of the settings' `repr`. Each adapter keeps the `Secret` to the line
   that sends it. Judge: integration test, gateway process with a Telegram token against a local stand-in that
   refuses it (and one whose failure carries the URL), grep `gateway.log`, `gateway_state.json`, `gateway status`
   output and `repr(settings)` for the token; broken variant (an adapter logging the raw value) shown failing.
2. Branded platform ids in the SDK (`hermes_plugin.ids`): `ChatId`, `ThreadId`, `UserId`, `PlatformMessageId` +
   `chat_id()`, `thread_id()`, `user_id()`, `platform_message_id()`; fields of `ChatRef`, `Sender`, `Inbound`,
   `ReplyTarget`, `SendResult`, `HomeChannel`; `hermes.gateway.types` re-exports; `py_types.py` counts direct
   brand calls outside the SDK's id module. Plugin note in `plans/plugins.md` "From gateway".
3. Config at assembly: `GatewaySettings`/`PlatformSettings` the only readers of the config tree; counts before/after.

## Interfaces changed (for the lead and the plugins lead)

| Name | One line |
|---|---|
| `hermes_plugin.ids` (`ChatId`, `ThreadId`, `UserId`, `PlatformMessageId`, `chat_id()`, `thread_id()`, `user_id()`, `platform_message_id()`, `InvalidPlatformId`) | Platform id brands; re-exported by `hermes.gateway.types` (with the module as `ids`). |
| `PlatformSettings.token`/`.api_key: Secret \| None`, `.secret(variable, key=None) -> Secret \| None`, `.credentials`, `.env()` refuses credential names (`config.is_credential`) | Credentials as `Secret` until the wire. |
| `_supervise.supervise(..., token: Secret \| None, hidden: Sequence[Secret])`, `take_token(dir, platform, Secret)`, `masked(text, hidden)` | The lock hashes a `Secret`; reasons logged/reported are masked. |
| `GatewaySettings.stranger/confirm_new/model/provider`, `config.stranger(value)` | Parsed at assembly. |

Ticks: slice 1 2c27958138 + 02fad4c2c5 + 74c45dde02; slice 2 4d17bd9a71 + c6c8266dd1; slice 3 c95d945664.

## Counts (before: 01e0f2a0e9)

`rg -c` summed over `src/hermes/gateway`: `dict[str, Any]` 293 lines (60 files), `Mapping[str, Any]` 133 (37 files),
`\bAny\b` 646 (85 files). `py_types.py`: hermes.gateway any 642, any_map 450, bare_id 180, brand_call 17, newtype 2;
hermes_plugin any 55, any_map 35, bare_id 15.

## Progress log (newest first)

- s2 (at 4d17bd9a71): 495 passed, 1 skipped, 1 xfailed, 2 failed, both failing on the base 01e0f2a0e9 too when run
  alone (`test_gateway_robust_order` every time; `test_gateway_main_home`: `main`'s fixture world has 2 routes for
  one chat). Home Assistant plugin suite green. Base checked in a throwaway worktree `tmp/gateway-types/base`.
- c6c8266dd1: adapters' `edit`/`delete`/`react` and the router's `route`/`reset`/`stamp` take `PlatformMessageId`.
- c95d945664 slice 3: `GatewaySettings` gains `stranger`, `confirm_new`, `model`, `provider` (parsed at assembly);
  `_commands` and the stranger policy stop reading the tree; `type: ignore` narrowings in config became matches;
  one-value payload helpers take `object`. What still holds the tree, and why: `Runtime.tree` feeds the shared
  slash registry (`hermes.slash`, cli's) and cron's `serve`/`request_run` (cron's API takes the tree);
  `PlatformSettings.extra` is each adapter's own block. Suites at c95d945664 (`tmp/gateway-types/s3.txt`, differentials on, `HERMES_MAIN` set): about 495 passed,
  1 skipped, 1 xfailed, 3 failed, all three failing on the base 01e0f2a0e9 too: `test_gateway_robust_order`,
  `test_gateway_main_home` (fixture side), `test_platform_matrix_format` (Hypothesis found
  `'$\x00$ HERMESTEXINLINE0HERMESTEXEND'`: the maths placeholder collides with user text; base fails it with the
  same database). Done; not done: Google Chat's service-account key, the API server's key, minted bearer tokens
  stay `str`; `dict[str, Any]` in adapter payload parsing; `Runtime.tree` (slash registry, cron API);
  `py_types_baseline.json` not ratcheted (the overall lead's merge).
- Counts at c95d945664 (before -> after): `rg` lines in `src/hermes/gateway`: `dict[str, Any]` 293 -> 293,
  `Mapping[str, Any]` 133 -> 131, `\bAny\b` 646 -> 618. `py_types.py` hermes.gateway: any 642 -> 604, any_map
  450 -> 448, ignore 11 -> 8, bare_id 180 -> 101, brand_call 17 -> 17, optional_bag 15 -> 15; hermes_plugin:
  bare_id 15 -> 11, newtype 0 -> 4. The `dict[str, Any]` lines are platform payloads inside adapters (out of scope
  beyond one-line fixes).
- Slice 2: 4d17bd9a71 (SDK `hermes_plugin.ids`; contract fields branded; 25 adapters brand at their payload
  parse; ledger/runtime/feed/egress/scheduler/host/HomeChannel carry the brands; `py_types.py` counts brand calls
  outside `hermes_plugin/ids.py`). The check is type-only (text or int): a grammar would raise inside an adapter's
  listen on a payload `main` accepted and turn one odd id into a reconnect loop. Plugin note written in
  `plans/plugins.md` "From gateway (run 4, types helper)". Suites at 4d17bd9a71 running (`tmp/gateway-types/s2.txt`).
  s1 (at 2c27958138): 3 failures from masking a non-credential first variable (SimpleX URL, email address; fixed
  in 4d17bd9a71: `token_is_credential`, lock key not masked); flaky under 4-shard load and not touched by the slice:
  `test_gateway_robust_order` (Hypothesis says "sometimes passed"), `test_gateway_session` teardown (lead's known
  flake), `test_platform_google_chat_http` named-profile prefix (stand-in timeout), `test_gateway_main_home` (the
  world `main` builds has 2 routes for one chat, a different chat each run: the fixture's side).
- Slice 1: 2c27958138 (Secret through config + 17 adapters, token lock, plugin bind), 02fad4c2c5 (supervisor masks
  every credential of the platform in reasons it logs/reports: `PlatformSettings.credentials`; integration judge
  `tests/integration/test_gateway_token_hidden.py`), then the property `tests/property/test_gateway_secret.py`.
  Broken variants all fail (`tmp/gateway-types/broken/`: `telegram-logs-token.txt`, `supervisor-unmasked.txt`,
  `settings-repr-secrets.txt`, `masked-short.txt`). Found on the way: before this slice a platform server that
  quotes the request back (401 with the path/Authorization in its error text) put the Telegram, Discord and Matrix
  tokens into `gateway_state.json`, `gateway.log` and `gateway status` (the unmasked variant shows exactly that).
  Suites at 2c27958138 running (`tmp/gateway-types/s1.txt`).
  Not covered: Google Chat's service-account key (read from a file/JSON, not from settings), the API server's
  `API_SERVER_KEY` (gateway settings, not a platform), MSGRAPH client state (name is not credential-shaped),
  the WhatsApp bridge's minted token; minted bearer tokens (Teams, Google) stay `str` inside their clients.
- Worktree and venv made from 01e0f2a0e9; plan written; slice 1 starting.

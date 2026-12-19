# Porting notes: google (hermes-official-plugins@b108680 `google/` 1.0.2) to plugin API 1.6

## What is carried
Only the **Google AI Ultra plan** provider (`google-ai-ultra`; main's other spellings `google-account`,
`solstice`, `solstice-oauth` are `[[provider]] names`). main's plugin also registered `gemini` (a Gemini API key);
Hermes' core still answers `gemini` model requests on its own native wire (src/hermes/model/providers.toml `[gemini]`,
an API key from the environment), and this port does not register it yet. `hermes auth add gemini` says main's words
for a home without the plugin ("Google (Gemini & Google AI Ultra) moved out of core ..."); with the plugin enabled
main asks for an API key, which this port does not do yet. main's plugin-only Gemini API key behaviour (key order
GOOGLE_API_KEY before GEMINI_API_KEY, the Interactions API for Gemini 3+ and `-latest` with
`providers.gemini.gemini_api`, long decode at xhigh/max/ultra, the free-tier key refusal in `hermes setup`, the key
in `hermes auth`) is plugin-api's next slice (S8, plans/plugin-api.md).

## Files
Kept from main with the smallest change that lets them run on API 1.6 (main's code is the reference; read them as a
diff): `account_auth.py` (Desktop OAuth + PKCE + ES256 DPoP, desktop-config, refresh, revoke, sign-out),
`account_store.py` (sub-keyed accounts, OS keychain or 0600 file, root-profile inheritance), `dpop.py`,
`account.py` (models, thinking ladders, retired ids), `account_client.py` (one stateless
`interactions:createPerUserQuota` request, retries and cooldown), `interactions.py`, `error_policy.py`,
`schema.py`, and `wire_common.py` (the pieces of main's `native_adapter.py` the Interactions wire uses).
Written for API 1.6: `provider.py` (the entry points), `env.py`, `errors.py`, `from_core.py` (what main imported
from Hermes' core: `bare_gemini_model_id`, `parse_retry_after_seconds`, the bounded error body; `clamp_effort` is in
`account.py`).

What changed in main's files and why:
- `hermes_cli.auth_constants.AuthError` -> `errors.AuthError`; `agent.secret_scope.get_secret` -> `env.get_secret`
  (the calling profile's declared secrets, set per call); `hermes_constants` homes -> `GoogleAccountStore.of_profile
  (plugin.home, plugin.root_home)`; `hermes_cli.auth.default_httpx_verify` -> httpx's default (it reads
  `SSL_CERT_FILE`); `hermes_user_agent` -> a fixed `hermes-agent (google plugin)`.
- main's `_iter_sse_events` split the event stream by hand; here httpx-sse reads it (the final event without its
  newline still counts, as main's pi#8997 fix made it).
- main's CLI and pool code (`google_auth_handler`, `_persist_google_pool_entry`, `_remove_pool_entries`, the pilot
  checks, `google_start_pkce_login`) is gone: Hermes keeps the pool rows. `sign_in` returns the credential with
  main's row fields; `sign_out` names the rows Hermes removes; `status` prints main's words.
- `GeminiNativeClient` (main's API-key client, 900 lines) is not carried; `GoogleAccountClient` keeps only what the
  per-user-quota method uses.

Not carried because nothing in the port calls them (main's core or its tests did): `ensure_fresh_access_token`,
`google_account_status` (the desktop card asks `status`), `redact_google_oauth_secrets`, `verify_dpop_proof` and its
key helpers, `jwk_thumbprint`, `classify_profile_api_error` (provider.py `_failure` maps the policy's decision),
the long-decode `continuation_request`/`event_token`, `reset_cooldowns`, the alternates/pool helpers,
`_setup_efforts` (no per-model effort picker for plugin providers yet), and four unused store methods.

Process-wide on purpose (as in main): the in-process lock per store file (`account_store._PATH_LOCKS`), per Google
account (`account_auth._REFRESH_LOCKS`), the desktop-config cache, and the account-level allowance cooldown. A
named profile reads the root profile's store, so every profile one process serves must share one lock per file and
per account; the file lock covers other processes.

## Decisions
- **Thought signatures.** main kept Gemini's thought signature on the tool call (`extra_content`); Hermes'
  transcript keeps a provider's `reasoning_details`, not a call's `extra_content`. The port streams each signature
  as a `reasoning_details` entry of type `google_signature` and puts it back where main's wire reads it before the
  next request, so a tool loop replays the real signature (not the skip marker main sends for an unsigned call).
- **Rows of new sign-ins.** Stored in main's shape (the plugin's fields at the top level, `expires_at_ms`), so main
  runs on a home this port signed in to (tests/differential: `test_main_runs_on_a_home_this_build_signed_in_to`).
- **Expired versus pilot rows in `status`.** main told an expired grant from a pre-DPoP pilot row by the pool row's
  status (`dead`); Hermes keeps a row's status to itself, so a row with a Google subject and no account reads as an
  expired session and a row without one as a pilot row.
- **Thinking for an id outside the list.** main fell back to the generic Gemini thinking mapping for an id a user
  typed outside the five listed models; the per-user-quota method serves only those five, so the port sends no
  thinking config for any other id (the request fails with Google's own unsupported-model error, as in main).
- **Sign-in words.** main printed one line, "Signed in to Google AI Ultra plan (<email>); credential <id> added to
  the pool."; here the plugin prints "Signed in to Google AI Ultra plan (<email>)." and Hermes' line for every
  sign-in follows ("Added google-ai-ultra credential #1: ..."). `hermes auth add --force-consent` does not reach
  the plugin's sign-in (the protocol carries no CLI flags), so a repeat sign-in never forces Google's consent page.
- **Desktop card.** The Accounts card shows Sign in, signed-in state and Disconnect (revoke) through the plugin;
  main's split "Sign out on this device" button is `hermes auth logout google-ai-ultra` here.
- **Gemini side tasks stream.** main's side tasks (titles, image descriptions, kanban triage, profile descriptions)
  asked Google with one unary request (no `"stream": true`); a plugin provider has one entry point, `stream(call)`,
  so here every request streams. Same API, model, key, input and answer (tests/differential:
  `test_a_profile_description_on_gemini_sends_what_main_sends` and the two vision cases).
- **Gemini's OpenAI-compatible surface.** main's `create_client` returned None for a base that is not Gemini's native
  API (`GEMINI_BASE_URL=.../v1beta/openai`, a proxy) so main's OpenAI client served it; a plugin provider has one
  transport, so such a base is refused in one plain message naming the custom endpoint that serves it (REASONS).
- **Per-model `gemini_api`.** `providers.gemini.models.<model>.gemini_api` is not read: plugin settings are typed
  scalars and lists; `providers.gemini.gemini_api` (the `gemini_api` setting's `config` location) is (REASONS).

# Bug classes: config-auth-providers

Slice: 1,642 scoped fixes (`^fix\((config|auth|models?|providers?|credential-pool|redact|env|yaml|setup|doctor|oauth|nous|openrouter|copilot)\)`,
2026-03..2026-12; auth 335, config 300, redact 206, models 163+59, doctor 128, providers 126+11, credential-pool 86)
plus ~1,000 unscoped keyword hits (`yaml|coerc|migrat|cooldown|redact|base_url|context_length`) over 41,841 fix subjects.
Recurrence counts below are subject-keyword greps (approximate, noted `≈`); SHAs are hand-checked.

Repro harness (all runs below used it): `. /home/dev/workspaces/_refs/tmp/cap/env.sh` (baseline venv python 3.14,
`PYTHONPATH=hermes-baseline`, `PYTHONDONTWRITEBYTECODE=1`, fresh `HERMES_HOME` under `_refs/tmp/cap/homeN`).
Scripts: `/home/dev/workspaces/_refs/tmp/cap/scripts/*.py`. Hypothesis is not installed in that venv; the probes are
hand-rolled random generators that a Hypothesis port should replace.

## CFG-LOST-UPDATE: concurrent config.yaml writers drop each other's edits
- Invariant: if two `hermes config set` (or any writers) each report success, both values are in config.yaml afterwards.
- Recurrence: ≈12 fixes, 2026-03-08..2026-12-09. SHAs: fadad820dd atomic write for config.yaml; 3667138d05 atomic write
  for .env; ca8f8dd5d8 serialize .env read-modify-write cycles with a file lock; 454f9fb76f a frozen worker's save keeps a
  live deletion instead of resurrecting it; 5f02a8c19e same-size config.yaml rewrite in one tick no longer served stale;
  b797e9d7b3 detect file replacements in stat-based cache signatures; c981386b1b all-tasks aux save under a per-key lock;
  a776e960f2 rollback and --restore never write config.yaml or .env over edits.
- Root cause pattern: every writer is read-whole-file / mutate / replace-whole-file. `.env` got a flock (ca8f8dd5d8);
  config.yaml only has an in-process `threading.RLock` (`hermes_cli/config.py:173 _CONFIG_LOCK`).
- Lives in: `hermes_cli/config.py:set_config_value` -> `_write_user_config` -> `atomic_config_replace`; `save_config`.
- Property test: Hypothesis stateful; generate N writer processes each doing k `set_config_value(distinct_key_i, v)`,
  real subprocesses over one temp HERMES_HOME; assert final raw config ⊇ every reported write.
- Formal model candidate: yes. State: file bytes, per-process {read snapshot, pending edit}; action read/modify/rename;
  safety: every acknowledged edit is in the final file.
- Counterexample in baseline: confirmed. `cfg_race.py`: two processes, each 30 `set_config_value("x_race.<p><i>", ...)`
  run in parallel on one home. Output: `a keys 27 /30  b keys 27 /30` (6 of 60 acknowledged writes lost, each printed `✓ Set`).
- Design that removes it by construction: one config store with a cross-process lock held across read-modify-write
  (or a per-key patch log applied under flock); writers submit patches, never whole documents.

## CFG-BLANK-READ-CLOBBER: a failed, empty or transient read becomes a write of defaults
- Invariant: a write never makes config.yaml lose a key the user had, whatever the preceding read returned (error, empty, partial).
- Recurrence: ≈23 config-scoped (306 incl. other readers that "keep last good"), 2026-03-23..2026-12-10. SHAs: db2f07c5cf a
  transient read error no longer wipes config.yaml; 061da070d2 transient read error not remembered as corrupt; b109adede6 /
  123c6f3a23 refuse unreadable config overwrites (one chokepoint); fe25806a6b retain last-known-good when config.yaml fails to
  parse; de2d6a1b93 fresh process recovers last good config instead of running on defaults; e7e0de4011 refuse overwriting
  populated config.yaml from a blank read; 5d800c425f / 6f79817454 keep blank-read guard through voice mirroring / model
  inheritance; f1133a3885 preserve full-size backups across shrink overwrites; 39dafc0668 (approval) empty config replaces LKG.
- Root cause pattern: "read failed" and "file is empty" are represented as the same `{}` as "user has no settings"; every new
  reader/writer path re-learns the distinction (EmptyConfigRead tag, `_refuse_failed_read`, `_refuse_empty_read_overwrite`).
- Lives in: `hermes_cli/config.py:_load_config_impl`, `_last_known_good_fallback`, `save_config`, `_write_config_state`;
  `hermes_cli/config_backups.py:backup_before_shrink`.
- Property test: Hypothesis stateful with a fault-injecting file layer (read -> OSError | b"" | truncated bytes | NUL bytes),
  interleaved with load/save/set ops; assert keys(final) ⊇ keys(last successfully parsed) − explicitly unset keys.
- Formal model candidate: yes. State: disk doc, last-good doc, reader result ∈ {Ok(doc), Empty, Err}; safety as above.
- Counterexample in baseline: none found (no-op save fuzz below never shrank a doc; read-fault injection not run).
- Design: the reader returns `Result[Doc, ReadError]` and the writer takes a patch plus the version it was based on;
  "no document" cannot be passed to a writer as a document.

## CFG-NOOP-SAVE: load -> save is not the identity (values, nulls, defaults, comments)
- Invariant: `save_config(load_config())` leaves the parsed user document (minus the version stamp) and its comments unchanged;
  saving never writes schema defaults the user did not set.
- Recurrence: ≈19 serializer + ≈28 default-materialization, 2026-03-28..2026-12-05. SHAs: bfdd5b7a99 stop round-trip writes
  from corrupting a commented config.yaml; 6866aa936e unsetting a commented key's last child keeps config.yaml valid;
  696cf79eff / 2d5ad8263 preserve section comments across empty/refill; 7f59505685 preserve long quoted scalars;
  6defe7eb6c preserve lossy decimals as strings; e4ea0a0ed7 preserve string-typed values; 93c5856bd5 saves drop explicit null;
  98488c4be4 save_config materialising schema defaults; c717be8ded one default-stripping chokepoint; 0ab90040ad preserve
  platforms on partial save; d539cd9004 write config.yaml as UTF-8.
- Root cause pattern: ruamel round-trip emitter quirks patched one by one (`hermes_yaml.py:_RoundTripEmitter`,
  `_move_comments_above_empty_values`, `ROUNDTRIP_YAML_WIDTH`), plus a merged-with-defaults dict saved back and then
  "stripped" by a second heuristic pass (`_strip_default_values`).
- Lives in: `hermes_yaml.py:safe_dump/roundtrip_yaml`; `hermes_cli/config.py:save_config`, `_canonicalize_config`, `_strip_default_values`.
- Property test: Hypothesis; generate nested docs from a grammar of keys (schema keys + unknown keys) and scalars (YAML 1.1
  specials, unicode incl. U+0085/U+2028, long strings, backslashes, null, empty {}/[]), plus random comment lines;
  write, `save_config(load_config())`, assert parsed-equal and every comment line still present.
- Formal model candidate: no.
- Counterexample in baseline: confirmed, two.
  (1) NEL: `hermes_yaml.safe_dump({"k": "\x85"})` -> `"k: '\x85  '\n"` reloads as `{'k': ' '}`; same through `roundtrip_yaml()`
  (probe in this report's session; 2 of 68 hand-picked scalars). 
  (2) `cfg_noop.py 0 300`: `model: {default: {x: 'off'}}` -> no-op save writes `default: ''`; `model.provider: []` -> `'[]'`,
  `3.5` -> `'3.5'` (canonicalization rewrites malformed user values on a save that changed nothing). With `model.*` excluded,
  400 random docs round-tripped cleanly.
- Design: keep the user's document as the only persisted object (CST/patch edits, never "merged then stripped"); a
  serializer contract test `parse(emit(x)) == x` over the full scalar domain gates the YAML library choice.

## CFG-SCALAR-COERCION: a typed string arrives at a reader as bool/int/float (or the reverse)
- Invariant: a value the user typed as text reads back as that exact text unless the key's declared type says otherwise.
- Recurrence: ≈51 across scopes, 2026-04-15..2026-12-09. SHAs: 2069de86bb model.provider survives config load as a string;
  d83dcb4c3a coerce YAML integer provider names; df50b5287e coerce profile route IDs to str for YAML ints; e4ea0a0ed7 preserve
  string-typed values; 6defe7eb6c preserve lossy decimals; 60039d5a3a accept 'on' as truthy for env flags; dc1881825d coerce
  only literal true/false on legacy-boolean keys; 138e482ed0 set coerces negatives/whitespace/null; 5a75ee30e4 (redact)
  credentials typed as numbers.
- Root cause pattern: YAML 1.1 implicit typing plus `hermes config set`'s own guesser (`_coerce_config_set_value`) decide type
  from the text when the schema is silent; there is no declared type for most keys (`_default_value_for_key` returns None for
  `agent.max_turns`, `model.context_length`, `model.base_url`, `model.api_key`).
- Lives in: `hermes_cli/config.py:_coerce_config_set_value`, `_default_value_for_key`; `hermes_yaml.py` (YAML 1.1 resolver).
- Property test: Hypothesis; for every key in a typed schema and every string s from (digits with leading zeros, `1e3`,
  `1_000`, `0x1F`, `on/off/yes/no/y/n`, dates, `~`): `set(k, s)` then `load()[k]` equals `schema[k].parse(s)`; for str keys == s.
- Formal model candidate: no.
- Counterexample in baseline: confirmed. Fresh home, `set_config_value(key, v, force=True)`:
  `model.api_key '0012345' -> 12345`; `x_custom.pin '0012345' -> 12345`; `agent.max_turns '1e3' -> 1000.0` (float turn limit);
  `model.base_url '0755' -> 755`; `platforms.matrix.extra.password '0012345' -> 12345`.
- Design: one typed config schema (frozen dataclasses / pydantic) is the parser; unknown keys stay strings; the YAML layer
  loads with the failsafe/JSON schema so typing never happens implicitly.

## CFG-MIGRATION: migration steps that re-run, half-run, or drop user pins
- Invariant: `migrate(migrate(x)) == migrate(x)`; a migration interrupted after step k and retried equals one uninterrupted
  run; a user-set value that differs from the old template default survives.
- Recurrence: ≈35, 2026-04-13..2026-12-09. SHAs: e6d9e144e8 make v48 one write so a retry never re-drops a restored pin;
  0ccc190805 make v44 one step; 0b29d8fe75 stamp migrations to the last step that succeeded; d1a08c9235 retired-key steps no
  longer depend on a stamp that does not prove they ran; a88bef98b2 stop the ladder rewriting unversioned configs;
  447f272289 migration 54 drops only the template-seeded cache_ttl 5m, never a user pin; cf3bda1848 run stamp-independent
  steps on a current-stamped config; 8cc66b3e1d tolerate malformed nested values; c449cd1af5 / 887295ba54 custom providers
  lost in v11->v12.
- Root cause pattern: a single integer stamp stands for "every step up to N ran"; steps have side effects beyond the stamp
  and cannot tell a template default from a user pin.
- Lives in: `hermes_cli/config_migrations.py`, `hermes_cli/config.py:migrate_config`, `config_version_stamp.py`.
- Property test: Hypothesis stateful; generate old-version docs (template-seeded values and user overrides marked), run
  migrate with a crash injected after random step k, retry; assert idempotence, crash-equivalence, user overrides preserved.
- Formal model candidate: yes. State: doc, stamp, per-step done flags; crash at any point; safety: final doc independent of crash point.
- Counterexample in baseline: none found for idempotence (`migr_idem.py`, 7 docs v1..v45 + unversioned: all stable on 2nd run).
  Noted: `agent: notamap` becomes `agent: {}` (a malformed user value silently replaced rather than reported); crash
  injection not run.
- Design: each step is a pure function doc->doc keyed by name with its own applied-marker written in the same atomic write;
  template provenance is recorded at seed time so "user pin" is data, not a guess.

## ENV-ROUNDTRIP: a value saved to .env does not read back as saved
- Invariant: `save_env_value(K, v)` then every reader (`load_env_file`, profile secret scope, process env) yields
  `normalize_env_value_for_write(K, v)` for K and leaves every other key unchanged.
- Recurrence: ≈40, 2026-03-06..2026-12-01. SHAs: 150afea942 quote env values containing hash; 6fba781945 preserve opaque .env
  values; 5c1ac6c70d strip `export ` prefix across three parsers; 0368a44b60 strip control chars; 0fe1e1d474 drop Unicode
  line breaks load_env would split on; 7ca83c2428 one .env write normalization for every value shape; 964258eaf4 preserve
  Unicode; (env) self-referential .env values resolve once instead of growing on every reload; 2026-05-20 strip null bytes.
- Root cause pattern: the writer (`_quote_env_value`: double quotes, escapes `\` and `"`) and the readers (dotenv tokenizer,
  then `${VAR}` expansion in `build_profile_secret_scope`) implement different grammars.
- Lives in: `hermes_cli/config.py:save_env_value`, `_quote_env_value`; `hermes_cli/profile_env.py:load_env_file`;
  `agent/secret_scope.py:build_profile_secret_scope`.
- Property test: Hypothesis; `v = text()` (incl. `$`, `${..}`, quotes, backslashes, `#`, tabs, unicode); save between two
  sentinel keys; assert all three readers return the normalized v and the sentinels survive.
- Formal model candidate: no.
- Counterexample in baseline: confirmed. `env_rt.py` (878 values, 2 key kinds): file tokenizer round-trips all, but the
  profile scope expands what the writer stored literally: `MY_SETTING='${HOME}' -> '/home/dev'`, `'${UNSET_XYZ:-d}' -> 'd'`,
  `':a${}' -> ':a'`; same for `MY_API_KEY`. A password containing `${` is silently changed.
- Design: one .env codec module owns both directions; values containing `$` are written single-quoted (no interpolation),
  and templates are a distinct, explicitly-authored form.

## SECRET-ROUTING: credentials land in config.yaml, masks get persisted as credentials
- Invariant: after any config write, config.yaml holds no literal credential (only `${VAR}`/`key_env` refs) and no redaction mask.
- Recurrence: ≈17 routing + ≈10 mask refusal, 2026-03-06..2026-11-27. SHAs: 6055adbe1b route API keys and tokens to .env;
  e5bdd74698 writers store credentials in .env and only a ref in config.yaml; 750ef49c07 route _SECRET-suffixed keys to .env;
  f8e8cacf35 route every UPPER_SNAKE key to .env by shape; 04bcb3720d keep launch-only keys out of env writers; cb7252fad7
  refuse to persist redacted credential masks; 2d26c7bdc2 match the whole fenced mask; 1fdc31b214 / 04a0c3cb95 preserve env refs
  on save; (model) 2026-04-26 avoid persisting key_env-resolved secrets.
- Root cause pattern: "is this a secret" is decided per writer by key shape, after type coercion, with `secret_ref_for`
  passing non-strings through untouched (`hermes_cli/config_secret_refs.py:241`).
- Lives in: `hermes_cli/config.py:set_config_value` (coerce at line ~3153, then `config_set_secret_value`);
  `hermes_cli/config_secret_refs.py:secret_ref_for`, `config_path_api_key_env`.
- Property test: Hypothesis; generate (credential-path key from schema ∪ plugin-declared secret fields, value from
  alnum/digit-only/mask-shaped strings); run each writer surface; assert config.yaml text contains neither v nor any mask.
- Formal model candidate: no.
- Counterexample in baseline: confirmed. Fresh home: `set_config_value("model.api_key", "0012345")` writes
  `model:\n  api_key: 12345` to config.yaml (plaintext and corrupted), while `"sk-proj-AAA…"` on the same key goes to
  `.env` as `HERMES_MODEL_API_KEY`. `set_config_value("platforms.matrix.extra.password", "hunter2hunter2")` stores the
  password in config.yaml.
- Design: secret-ness is a schema attribute of the field; the config model types it `Secret[str]` whose only persisted
  form is a ref, so a writer cannot serialize it inline.

## CRED-ENDPOINT-BINDING: a credential is sent to an origin it was not entered for
- Invariant: every outbound request's credential was registered for that request's origin (scheme, host, port).
- Recurrence: ≈140, 2026-03-21..2026-12-09. SHAs: d9b763e0d4 a stored endpoint key stays with its endpoint; b371a99e06 never
  send a custom endpoint's stored key to a new host; f31621bf0a a pooled key added for an endpoint never follows it to a new
  host; dad79d75f4 keep the Claude Code token off a Foundry endpoint; aaf0d7a57e relay probe sends a provider's key only to
  its own origin; c4b11f7e47 refuse a named provider's key on a foreign base_url; ed6414fd6d keep a built-in's key off a
  custom entry sharing its name; 3b44efe39b same-URL named provider keeps its own key; 7931cebc21 openrouter.ai bare custom.
- Root cause pattern: credentials are looked up by provider name, pool key, env var name or URL string in a dozen resolvers;
  the binding (key -> origin) is not stored with the key, so each resolver re-derives it.
- Lives in: `agent/credential_pool.py:resolve_runtime_pool_key`, `get_custom_provider_pool_key`,
  `credential_pool_entry_serves_endpoint`; `hermes_cli/runtime_provider*.py`; `hermes_cli/models.py` probes.
- Property test: Hypothesis; generate configs (built-ins, providers:/custom_providers entries sharing URLs and names,
  pooled keys with recorded origins, model.base_url overrides, alias picks); resolve (provider, model) on every surface
  (runtime, aux, delegation, catalog probe, doctor); assert key.origin == origin(resolved base_url).
- Formal model candidate: yes. State: keys{origin}, routes{provider->url}, switch/pick actions; safety: no send(key, url)
  with origin mismatch.
- Counterexample in baseline: confirmed (identity split), suspected (wrong-key egress). Config `providers.mylab.base_url:
  https://LAB.example.com/v1`: `get_custom_provider_pool_key("https://lab.example.com/v1") -> None` and
  `resolve_runtime_pool_key("custom", same) -> 'custom'`, while `"https://LAB.example.com/v1/" -> 'mylab'`. The same endpoint
  spelled with a lowercase host leaves its own pool and lands in the bare `custom` pool (whatever key that holds).
- Design: a credential record carries its origin; the HTTP client refuses to attach a credential whose origin differs from
  the request URL (one egress check instead of per-resolver guards).

## URL-IDENTITY: no single notion of "same endpoint"
- Invariant: two base_url spellings are the same endpoint in one module iff they are in every module.
- Recurrence: ≈120 (noisy), 2026-03-12..2026-12-09. SHAs: 48ac94872a canonical-URL check covers OpenRouter and equivalent
  spellings; b73180a06d (cron) localhost/127.0.0.1/::1 as one host; bfed949796 known vendor matched by hostname, not substring;
  da0b4467c8 resolve a providers: key that carries uppercase; 9a65b80fd5 / b6bc300b28 delegation base_url matching;
  7217353c58 keep model.api_key with model.base_url when CUSTOM_BASE_URL points elsewhere; a97e50c80d env *_BASE_URL equal to default.
- Root cause pattern: ≥11 local normalizers (`rstrip("/")`, `.lower()`, or `urlsplit`): `agent/credential_pool.py:_norm_url`,
  `hermes_cli/model_switch_providers.py:_norm_url`, `hermes_cli/route_identity.py:normalize_route_base_url`,
  `hermes_cli/main.py:_norm_base_url`, `hermes_cli/runtime_provider_custom.py:_normalize_base_url_for_match`,
  `agent/model_metadata.py:_normalize_base_url`, `agent/agent_init.py:_normalized_custom_base_url`,
  `hermes_cli/fallback_config.py`, `agent/subagents/config.py`, `cron/jobs_normalize.py`, `agent/anthropic_endpoints.py`.
- Property test: Hypothesis; generate a URL and equivalent spellings (host case, default port, trailing slash, empty query,
  IDNA); assert every normalizer partitions them identically and each is idempotent.
- Formal model candidate: no.
- Counterexample in baseline: confirmed. For `https://API.Example.com/v1 ~ https://api.example.com/v1`: pool, metadata,
  agent_init say DIFF; switch, route_identity, main, runtime_custom say same. For `:443` only route_identity says same.
  For `/V1 ~ /v1`, main/switch/runtime_custom say same, route_identity says DIFF.
- Design: one `Endpoint` value type parsed at config entry (frozen dataclass, scheme/host/port/path) with `__eq__`;
  strings never compared.

## PROVIDER-ALIAS: one provider name resolves to different providers on different surfaces
- Invariant: for any provider string s, every surface (main runtime, /model, auth, aux, vision, image routing, fallback)
  maps s to the same canonical id, case-insensitively and idempotently.
- Recurrence: ≈52, 2026-03-28..2026-11-30. SHAs: b730c2955a normalize direct provider ids in auxiliary routing;
  393ffff04f resolve the chatgpt alias in the /model parser and hermes auth login too; 79d012bd25 match alias ownership on
  the resolved id; 72bb27236b a plugin alias names the same provider whether or not models.dev loads; da0b4467c8 / 846f794f77
  providers: keys with uppercase; d83dcb4c3a YAML integer provider names; 7a5c715844 unify local aliases to custom.
- Root cause pattern: separate alias tables per surface (`hermes_cli/models.py:normalize_provider`,
  `hermes_cli/providers.py:normalize_provider`, `hermes_cli/model_normalize.py:_normalize_provider_alias`,
  `agent/auxiliary_client.py:_normalize_aux_provider`, `_normalize_vision_provider`, `agent/image_routing.py:_canonical_provider`,
  `hermes_cli/fallback_config.py:_normalize_provider_id`, `auth_commands._normalize_provider`).
- Property test: Hypothesis; `s` from the union of all alias keys and canonical ids with random case/whitespace; assert all
  normalizers agree, `f(f(s)) == f(s)`, `f(s.upper()) == f(s)`.
- Formal model candidate: no.
- Counterexample in baseline: confirmed. 12 of 32 names disagree. `qwen`: main -> `alibaba`, aux/vision/image -> `qwen-oauth`
  (different provider and credential). `google`: main `google`, aux `gemini`. `opencode`: main `opencode`, aux `opencode-zen`.
  `kimi`: main `kimi-for-coding`, aux `kimi-coding`. `image_routing._canonical_provider('Claude') -> 'claude'` but
  `('claude') -> 'anthropic'` (case-sensitive, not idempotent).
- Design: one provider registry with one alias table and one `ProviderId` parse at config entry; surfaces receive the parsed id.

## CTX-LENGTH: model -> context window resolves to the wrong family entry
- Invariant: a model id resolves to its own family's window; a dated/variant/vendor-prefixed spelling of a known model
  resolves to the same window as the bare id.
- Recurrence: ≈21 tight (≈84 broad), 2026-03-17..2026-12-01. SHAs: 9db75fcfc2 fuzzy match prefers longest key; 967c325da8 read
  OpenRouter live context_length before hardcoded catch-all; 284ee03df1 :nitro/:floor routing variants; 24b086b816 unloaded
  local models fell to the 131K qwen catch-all; 46f669702f Claude Mythos 1M window; bfed949796 vendor by hostname not substring;
  f14db1b4fe / 6def7ce1df context-length cache serialized / atomic.
- Root cause pattern: lookup is substring containment after `.`->`-` (`agent/model_metadata.py:_catalog_key_matches`,
  `_longest_key_match`, `_normalize_model_version`), with no token boundary, and table keys are not lowercased while the
  probe is.
- Lives in: `agent/model_metadata.py:_longest_key_match`, `DEFAULT_CONTEXT_LENGTHS` (line 301).
- Property test: Hypothesis; for each table key k and generated decorations (vendor prefix, `-YYYYMMDD`, `-MMDD`, `:nitro`,
  case), assert lookup(decorate(k)) == table[k]; plus "no key resolves to a sibling with a longer version string".
- Formal model candidate: no.
- Counterexample in baseline: confirmed (14 of 134 keys). `glm-5-20250101 -> ('glm-5.2', 1048576)` (glm-5 is 204,800);
  `grok-4-20260101 -> ('grok-4.20', 1000000)` (grok-4 is 256,000): `grok-4.20` normalizes to `grok-4-20`, a substring of the
  date. Keys `deepseek-ai/DeepSeek-V3.2` (65,536) and `zai-org/GLM-5` (202,752) can never match (mixed case vs lowercased
  probe); they resolve to the 128K `deepseek` / 204,800 `glm-5` entries.
- Design: parse model ids into (vendor, family, version tuple, variant, date) and look up by exact family+version prefix on
  token boundaries; lowercase table keys at load.

## POOL-STATE-MERGE: cross-process credential-pool status (cooldown/reset/add) lost
- Invariant: the last status-changing action on an entry (mark exhausted, reset, add, remove) wins in auth.json, regardless of
  which process's stale in-memory pool performs it.
- Recurrence: ≈54, 2026-06-05..2026-12-05. SHAs: 8b4c29f0f0 preserve concurrently-added credentials on pool rewrite;
  3d67f00fe1 stop lost-update cooldown erasure and wrong-key quarantine; 4075c8fd5a lock the quarantine read-modify-write;
  fe859a1f55 clear exhaustion state on key rotation; 8378551311 make `hermes auth reset` actually clear a binding cooldown;
  a564f77746 auth reset survives a live session's next pool flush; eb9a3a7a33 an explicit reset stays reset under a
  long-running session; 520146b17f a reset from another process clears cooldown kinds too.
- Root cause pattern: each process holds a full copy of the pool and writes the whole row list back; the store-side merge
  (`hermes_cli/auth.py:write_credential_pool`, `_merge_pool_row_generation`, `status_cleared_ids`) and the pre-write sync
  (`CredentialPool._store_synced`) are hand-rolled per-field recency rules.
- Lives in: `agent/credential_pool.py:CredentialPool._persist`, `_mark_failed_entry`; `agent/credential_pool_admin.py:reset_status`.
- Property test: Hypothesis RuleBasedStateMachine: bundles of pools (processes) over one temp auth.json; rules mark/reset/
  add/reload on random pool; model = last action per entry; invariant after every rule: store status == model.
- Formal model candidate: yes. State: store rows {status, last_status_at, status_cleared_at}, per-process snapshots;
  actions mark/reset/persist/sync; safety: a reset after a mark is never undone by the reset's own persist.
- Counterexample in baseline: confirmed. `pool_interleave.py 0 40`: 4/40 traces violate. Minimal: two pools A, B loaded;
  `B.mark_exhausted_and_rotate(status_code=402, credential_id="e1")`; then `A.reset_status("e1")` returns the cleared entry,
  but auth.json still has `('exhausted', status_cleared_at=None)` (gap 10 ms and 1.2 s alike). A fresh pool's reset works.
  `hermes auth reset` (`auth_commands.py:715`) has this window between `load_pool` and `reset_status`.
- Design: pool state is an append-only event log (or per-entry CAS with a version) in the store; processes never write
  snapshots back.

## OAUTH-SINGLE-USE-REFRESH: a rotating refresh token is spent twice or a rotation is lost
- Invariant: a single-use refresh token is POSTed at most once across all processes/profiles, and the pair it returns is
  durably the one every reader adopts next.
- Recurrence: ≈121, 2026-03-26..2026-12-05. SHAs: da6d5fcd13 serialize Codex OAuth pool refresh under the auth-store lock;
  739dc6d198 Anthropic cross-process refresh race; 3312947e14 concurrent Nous 401 recovery adopts a peer's refresh;
  b4403a942a durable spent-rotation sidecar registry; d2f54de2cc bind stale pool writes to token generation; b5bce5c622 two
  rotations in one iat second order by obtained_at; 43ccb187f8 never adopt a spent-but-uncommitted rotation; dfbc46684f a
  failed save no longer makes the pool-row sync replay a spent token.
- Root cause pattern: one grant is copied into several stores (profile auth.json, root auth.json, provider singleton files,
  pool rows); POST and commit are separate steps under different locks.
- Lives in: `agent/credential_pool.py:_refresh_entry_impl`, `_commit_rotation`, `_commit_anthropic_rotation`,
  `_sync_entry_from_auth_store`; `hermes_cli/auth.py` (`_auth_store_lock`), `hermes_cli/auth_codex.py`, `auth_nous.py`.
- Property test: Hypothesis stateful with a fake OAuth server that invalidates a refresh token on first use; N workers do
  expire/refresh/401-recover/save-fail at random interleavings; assert no token is POSTed twice and final stored pair is live.
- Formal model candidate: yes (highest value in slice). State: server {valid RT}, stores {pair, generation}, per-process
  {held pair, in-flight POST}; actions read/POST/commit/crash; safety: no double-spend, no committed dead pair; liveness: a
  live pair is reachable.
- Counterexample in baseline: suspected (not run; needs the fake server). Why: rotation state lives in ≥3 stores and the
  last 30 days of fixes still adjust the commit/adopt rule (12-01 x9).
- Design: one grant store per grant (no copies); refresh = lock, re-read, POST, commit in one critical section; everyone
  else only reads.

## READ-SURFACE-DIVERGENCE: status/doctor/pickers re-resolve differently from a turn, or mutate auth
- Invariant: a read-only surface (status, doctor, auth list, /model picker) reports exactly what the runtime resolver would
  do and leaves auth.json and token files byte-identical.
- Recurrence: ≈13 mutate + ≈15 parity, 2026-05-01..2026-12-03. SHAs: 0764163f80 stop JWT refreshes from status polling;
  5ea2e0a0bc refresh-free Nous status snapshot; d43c9622f3 status and doctor Codex reads never adopt, refresh or persist;
  8d390b4656 doctor never refreshes a Qwen token; bec28bbe44 doctor's credential row asks the runtime's resolver; ff4a866ae0
  credential row reads the file the way a turn does; b02de3d46d probe the endpoint the runtime resolves; 77b3a2b032 legacy
  custom_providers spellings like the runtime.
- Root cause pattern: diagnostic code re-implements resolution (key-name lists, its own config reads) and calls the same
  functions that refresh on read.
- Lives in: `hermes_cli/doctor*.py`, `hermes_cli/status*.py`, `hermes_cli/auth_commands.py`, `hermes_cli/auth_model_picker.py`.
- Property test: Hypothesis; generate configs+auth stores; assert `doctor_verdict(cfg) == runtime_resolve(cfg).ok` and
  sha256(auth files) unchanged across doctor/status/list/picker.
- Formal model candidate: no.
- Counterexample in baseline: none found (not run).
- Design: resolution returns a pure `Route` plan; runtime executes it, doctor prints it; refresh is a separate explicit action.

## ROUTE-SWITCH-STALE: switching provider/model keeps the previous route's fields
- Invariant: after switching to provider P (any surface: config set, /model, picker, fallback), the effective route equals
  a fresh resolution of P (base_url, key source, api_mode, context pin), independent of switch history.
- Recurrence: ≈120 (noisy), 2026-03-15..2026-12-09. SHAs: c253b07380 clear stale endpoint credentials across switches;
  39d46d944e clear stale model.base_url on provider change; 250e12e760 provider switch drops the previous route (#113719);
  68ebb2c996 clear the stale model.key_env pointer; 40caaacdef aux provider switch drops its stale route; (copilot) 2026-10-02
  recompute api_mode on fallback; (model) 2026-09-13 custom-to-custom switch drops the previous inline api_key; a15a9bc066
  gateway launch at another endpoint drops api_mode and context_length.
- Root cause pattern: the route is a bag of sibling keys in `model:` that any writer may set; a switch must know which
  siblings belong to the old provider.
- Lives in: `hermes_cli/config_route_guard.py:stale_route_notice`, `hermes_cli/route_identity.py:drop_stale_model_route`,
  `hermes_cli/config.py:clear_model_endpoint_credentials`, `hermes_cli/model_switch*.py`.
- Property test: Hypothesis stateful; random sequences of switches across surfaces; invariant resolve(state) == resolve(fresh(P)).
- Formal model candidate: yes. State: model block fields, provider; actions switch(P, surface).
- Counterexample in baseline: confirmed, but warned by design. `model: {provider: custom, base_url: http://localhost:8080/v1,
  api_mode: anthropic_messages, context_length: 32768, key_env: LOCAL_KEY}` then `set_config_value("model.provider",
  "openrouter")`: all five route fields stay; output warns "model.base_url ... still applies to openrouter — requests go there".
  `key_env` is kept on `model.*` (only the aux branch drops key fields, `config_route_guard.py:124`).
- Design: a route is one tagged value (`provider` + its own fields) replaced atomically; switching replaces the value.

## PROFILE-SCOPE-ENV: secrets/env read or published under the wrong profile
- Invariant: a value read or written for profile X comes from / lands in X's .env and secret scope only.
- Recurrence: ≈26, 2026-06-28..2026-12-09. SHAs: ed1170cd8b make get_env_value scope-aware; b53c50cf8a resolve ${VAR}
  refs through the profile secret scope; 2475335443 keep .env publishes inside the routed profile under multiplex;
  82dc56a5fc unscoped read for a served profile takes its own ${VAR}; 73e9777cbf /reload keeps launch credentials;
  (env) 2026-09-28 skip a launch-home dotenv load inside a foreign routed turn; fbb0d0a6da ${VAR} in .env resolve in scope.
- Root cause pattern: `os.environ` is both the launch profile's store and the process-global one; every reader picks.
- Lives in: `agent/secret_scope.py`, `hermes_cli/config.py:_publish_env_value`, `get_env_value`, `hermes_cli/env_loader.py`.
- Property test: Hypothesis stateful; two temp homes with disjoint keys; interleave routed reads/writes/reloads; assert no
  cross-home value is observed.
- Formal model candidate: yes (shared with the gateway slice). State: per-home env, os.environ, bound scope.
- Counterexample in baseline: none found (not run; overlaps gateway slice).
- Design: no ambient env reads; a `ProfileContext` object is passed and is the only secret source.

## REDACT-LEAK: a credential shape escapes redaction
- Invariant: for any registered credential shape s embedded in any surrounding text, redacted output contains no ≥8-char
  substring of s's secret body.
- Recurrence: ≈113, 2026-06-21..2026-12-07. SHAs: 14f6250510 mixed-case Authorization headers; 8563fe3435 env suffix keys,
  control-char splits, process(list); 7052cf8615 glued refresh tokens split by control chars; 242773e9dd Discord tokens glued
  to escape spellings; 5a75ee30e4 credentials typed as numbers; 81fd6d89e5 .npmrc value starting with ${VAR}; (redact)
  2026-11-15 mask a key an overlapping prefix match hid.
- Root cause pattern: ~200 independent regex passes over raw text, each with its own boundary rules, gates and exemptions
  (`agent/redact.py` 1,996 lines + 20 `redact_*.py` modules); a new context (escape, ANSI, glue) needs a new pass.
- Lives in: `agent/redact.py:redact_sensitive_text`, `redact_terminal_output`, `_PREFIX_PATTERNS`.
- Property test: Hypothesis; secret = sampled vendor grammar; context = composition of wrappers (JSON, repr, header, URL
  query, env assignment, CLI flag, ANSI split, backslash-escape, control-char split, glue to identifier); assert no leak.
- Formal model candidate: no.
- Counterexample in baseline: none found. `redact_fuzz.py 1`: 4,000 cases (11 vendor shapes x 23 contexts incl. ANSI split
  mid-token): 0 leaks.
- Design: tokenize once (shell/JSON/URL/ANSI-aware) and classify tokens; registered exact-value secrets matched by
  Aho-Corasick on the normalized stream.

## REDACT-CORRUPTION: redaction rewrites non-secret output
- Invariant: text with no credential is returned unchanged; when a secret is masked, bytes outside the secret are unchanged.
- Recurrence: ≈56, 2026-04-27..2026-12-07. SHAs: 674e16e7c6 stop DB-connstr redaction corrupting code output; b41eee450b stop
  masking prose words (Secretary, tokenizer, author=); ed3df402a6 basic-pair rule mangling tags, timestamps, registry paths;
  533b43663a dash-prefixed words are not CLI flags; 5f66c36470 pass web URLs through; 82a26feefe leave --help metavars alone;
  4f8bb8eb00 keep config literals, version stamps, auth scheme words.
- Root cause pattern: same as REDACT-LEAK; recall is raised by widening regexes, which then hit code and prose.
- Lives in: `agent/redact.py:redact_sensitive_text`, `_GENERIC_SK_PATTERN` (line 143), ENV/JSON assignment passes.
- Property test: Hypothesis; generate benign corpora (identifiers, package names, code lines with keyword-named variables,
  URLs w/o credentials, digests, timestamps); assert `R(x) == x`; for masked inputs assert diff confined to the secret span.
- Formal model candidate: no.
- Counterexample in baseline: confirmed. `redact_terminal_output("Collecting sk-learn-extra\n  Downloading
  sk_learn_extra-0.2.0.tar.gz\n", "pip install sk-learn-extra")` -> `"Collecting ***\n  Downloading ***-0.2.0.tar.gz\n"`;
  `ls` output `sk-learn-extra-0.2.0` -> `sk-lea....2.0`. `redact_sensitive_text("fn(api_key=api_key, token=token)")` ->
  `"fn(api_key=*** token=token)"` (comma deleted); `"auth=basic"` -> `"auth=***"`. 75 of 20,000 repo source lines change
  under default flags (`redact_fp.py`).
- Design: masks replace only the classified token's span; classification needs a credential grammar or a registered value,
  never a bare keyword.

## REDACT-ALGEBRA: redaction must be idempotent and linear-time
- Invariant: `R(R(x)) == R(x)`; runtime of R is O(len(x)) on any input.
- Recurrence: ≈10 idempotence + ≈6 ReDoS, 2026-08-31..2026-12-07. SHAs: 5280dec0ee repr pass leaves already-masked values;
  aebc71d78c dotted sk- body cannot span "..", so masks survive a second pass; 535dcb2f8e repeat the leaf pass until it
  settles; 57234f3c8f leave an already-masked header alone; fb4553d477 linear-time connstr scan; ba0f5839d4 keep lowercase
  assignment scans linear; 2fbd2a2ff6 numeric-field scan linear on long backslash runs.
- Root cause pattern: masks are themselves text that later passes re-match; nested quantifiers in hand-written regexes.
- Lives in: `agent/redact.py`, `agent/redact_connstr.py`, `agent/redact_structured.py`.
- Property test: Hypothesis; idempotence over the REDACT-LEAK generator output; timing property over `unit * n` for units
  drawn from regex metacharacters and pattern prefixes, assert t(4n)/t(n) < 6.
- Formal model candidate: no.
- Counterexample in baseline: none found. 4,000 idempotence cases: 0 changes on second pass. `redact_time.py`: 26 adversarial
  units (backslash, `key=`, `sk-a.`, `"token": 1`, netrc, connstr, ...) at 2k/8k/32k chars all scale x3.1..x4.6 per 4x (linear).
- Design: single-pass tokenizer (linear by construction) emitting masks as a distinct token type that no rule matches.

## Summary

| class id | recurrence (≈) | test tool | counterexample |
|---|---|---|---|
| CFG-LOST-UPDATE | 12 | Hypothesis stateful (subprocesses) | confirmed (6/60 writes lost) |
| CFG-BLANK-READ-CLOBBER | 23 | Hypothesis stateful + fault-injected FS | none found (fault injection not run) |
| CFG-NOOP-SAVE | 47 | Hypothesis | confirmed (U+0085 -> space; malformed model.* rewritten) |
| CFG-SCALAR-COERCION | 51 | Hypothesis | confirmed (`0012345` -> 12345, `1e3` -> 1000.0) |
| CFG-MIGRATION | 35 | Hypothesis stateful (crash injection) | none found (idempotent on 7 docs) |
| ENV-ROUNDTRIP | 40 | Hypothesis | confirmed (`${HOME}` saved, expanded on read) |
| SECRET-ROUTING | 27 | Hypothesis | confirmed (`model.api_key 0012345` plaintext in config.yaml) |
| CRED-ENDPOINT-BINDING | 140 | Hypothesis stateful | confirmed identity split; egress suspected |
| URL-IDENTITY | 120 | Hypothesis | confirmed (7 normalizers, 3 disagreement patterns) |
| PROVIDER-ALIAS | 52 | Hypothesis | confirmed (`qwen` -> alibaba vs qwen-oauth) |
| CTX-LENGTH | 21 | Hypothesis | confirmed (`glm-5-20250101` -> 1,048,576) |
| POOL-STATE-MERGE | 54 | Hypothesis RuleBasedStateMachine | confirmed (stale reset lost) |
| OAUTH-SINGLE-USE-REFRESH | 121 | Hypothesis stateful + fake OAuth server; TLA+ | suspected |
| READ-SURFACE-DIVERGENCE | 28 | Hypothesis | none found (not run) |
| ROUTE-SWITCH-STALE | 120 | Hypothesis stateful | confirmed (kept with warning, by design) |
| PROFILE-SCOPE-ENV | 26 | Hypothesis stateful | none found (not run) |
| REDACT-LEAK | 113 | Hypothesis | none found (4,000 cases) |
| REDACT-CORRUPTION | 56 | Hypothesis | confirmed (`sk-learn-extra` -> `***`, comma eaten) |
| REDACT-ALGEBRA | 16 | Hypothesis (+ timing) | none found |

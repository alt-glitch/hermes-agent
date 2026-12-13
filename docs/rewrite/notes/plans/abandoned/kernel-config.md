# Plan: kernel-config (config half of `hermes_core`)

Worktree `/home/dev/workspaces/_refs/wt/kernel-config`, branch `rw/kernel-config`.
Lead: kernel-config. Depends on `rw/kernel` (`hermes_core.home`, `hermes_core.fs`) for `ConfigStore` only.

## Scope

New: `hermes_core/config/` (`Config`, `ConfigStore`, `EnvFile`, schema table, migration ladder),
`hermes_core/endpoint.py` (`Endpoint`, `ProviderId`), `hermes_core/text.py` (`strip_ansi`,
`split_message`), `hermes_core/redact.py` (`Redactor`).
Old code replaced (19.5k lines): `hermes_cli/config*.py`, `hermes_cli/cli_config_load.py`,
`hermes_yaml.py`, `hermes_cli/dotenv_parser.py`, `hermes_cli/profile_env.py`, `.env` writers in
`hermes_cli/config.py`, `agent/redact*.py`, `agent/redaction/`, `utils/text.py` sanitizers.
Facade obligation: 314 names imported by other subsystems, listed in
`/home/dev/workspaces/_refs/notes/plans/kernel-config-facade.txt` (computed by
`_refs/tmp/kc/scripts/ext_names.py`; re-run before deleting any module).

## Core types (data shapes first)

```python
# hermes_core/config/schema.py
class Kind(Enum): STR, INT, FLOAT, NUMBER, BOOL, LIST, MAP, ANY
@dataclass(frozen=True, slots=True)
class Field:                      # one leaf of config.yaml
    path: tuple[str, ...]; default: object; kind: Kind; nullable: bool
    secret: bool                  # routed to .env as a ${REF}; never written inline
    choices: tuple[str, ...] = (); doc: str = ""
@dataclass(frozen=True, slots=True)
class EnvVar:                     # one row of the optional env-var table (config check/show)
    name: str; description: str; prompt: str; url: str | None; password: bool
    category: str; tools: tuple[str, ...] = (); advanced: bool = False
CONFIG_VERSION = 57
def field(path) -> Field | None; def defaults() -> dict; def is_secret_path(path) -> bool
def parse_value(path, text) -> object      # `config set` typing: schema type, else lossless guess

# hermes_core/config/yaml.py
def load(text) -> dict                      # YAML 1.1, schema-typed: a Str field keeps its source text
def render_scalar(value) -> str             # parse(render(v)) == v for every scalar, incl. NEL/U+2028
class Document:                             # the user's file: text + node spans; edits patch spans
    @classmethod parse(text) -> Document;  data: dict
    def set(path, value) -> None; def delete(path) -> bool; def text -> str  # untouched bytes stay

# hermes_core/config/env.py
class EnvFile:                              # one .env grammar for read and write
    @classmethod parse(raw: bytes) -> EnvFile;  values: Mapping[str, str]
    def set(name, value) -> None; def delete(name) -> bool; def render() -> bytes

# hermes_core/config/layers.py
@dataclass(frozen=True) class Config:      # immutable merged snapshot of one profile
    def get(key: str, default=...) -> Any;  def to_dict() -> dict
def merge(defaults, user) -> dict; def expand(tree, env: Mapping[str, str]) -> tree
def overlay(tree, managed) -> tree

# hermes_core/config/store.py
ReadResult = Parsed(doc, version) | Missing | Unreadable(error) | Malformed(error)
class ConfigStore:                          # one per Home
    def load(env) -> Config;  def read() -> ReadResult
    def update(change: Callable[[Document], None]) -> Config   # whole RMW under FileLock
    def set_secret(name, value) / delete_secret(name)           # .env under its own FileLock

# hermes_core/endpoint.py
@dataclass(frozen=True, slots=True) class Endpoint: scheme; host; port; path  # parse() only ctor
@dataclass(frozen=True, slots=True) class ProviderId: name                     # parse() via ONE alias table

# hermes_core/text.py
def strip_ansi(text) -> str                 # single-pass tokenizer; idempotent; no ESC/C1 left
def split_message(text, limit, *, len_fn=len) -> list[str]   # fence-aware, never over limit

# hermes_core/redact.py
@dataclass(frozen=True) class RedactPolicy: enabled: bool; phone_numbers: bool   # fixed at boot
class Redacted(str)                         # only Redactor.redact() builds one
class Redactor: def redact(text) -> Redacted; def stream() -> StreamRedactor
def cap(text: Redacted, limit, ...) -> Redacted   # truncation accepts only redacted text (TS11)
```

## Modules and line budgets

| Module | Job | Budget |
|---|---|---:|
| `hermes_core/config/schema.py` | types, accessors, secret rule, `config set` typing | 250 |
| `hermes_core/config/table.py` | data: every key, default, type, doc | 1,400 |
| `hermes_core/config/envvars.py` | data: optional env-var table | 450 |
| `hermes_core/config/yaml.py` | typed reader, scalar renderer, span-patching `Document` | 450 |
| `hermes_core/config/env.py` | `.env` codec + locked writer | 250 |
| `hermes_core/config/layers.py` | merge, `${VAR}` expansion, managed overlay, `Config` | 200 |
| `hermes_core/config/migrations.py` | v12..v57 ladder as pure steps | 450 |
| `hermes_core/config/store.py` | `ConfigStore` on `Home` + `FileLock` | 300 |
| `hermes_core/endpoint.py` | `Endpoint`, `ProviderId`, alias table | 300 |
| `hermes_core/text.py` | ANSI/control sanitizers, message splitter | 350 |
| `hermes_core/redact.py` (or `redact/`) | rule table, tokenizer, `Redactor`, `cap` | 1,200 |

## Units of work (ordered; owner; what it replaces; check)

RESUME STATE (after host crash, run 2): in-flight work at crash = three strands, committed one by one:
A redact facade (`agent/redact*.py`, `agent/redaction/*`, `hermes_core/redact/*` tweaks,
`tests/property/test_core_redact.py`); B migrations (`hermes_core/config/migration_table.py`,
`migrations.py`, their property + differential tests); C config write path on `Document`/`ConfigStore`
(`utils/files.py` roundtrip writers, `hermes_cli/config.py` `ReadTree` rebase in `save_config`,
`config_backend.py`, `config_strict_read.py`, `hermes_core/config/{yaml,store,layers}.py`,
`tests/property/test_core_config_yaml.py`). U2 (endpoint) delegated to a child in run 2.

- [x] U0 me: plan; `hermes_core/__init__.py`; `pyproject` include `hermes_core*`; re-sync venv.
- [x] U1 agent T (`d51383c316`): `text.py` + `tests/property/test_core_text.py` (UNS-3, GD-01); `utils/text.py`
      becomes a facade. Check: property tests + broken-variant run; differential vs baseline splitter.
- [x] U2 child (run 2, `389e5fd0e8`; variants `_refs/tmp/kernel-config/endpoint/broken_variants.json`): `endpoint.py` + `tests/property/test_core_endpoint.py` (URL-IDENTITY,
      PROVIDER-ALIAS); report the exact old normalizers / alias tables owners must replace.
      Research from run 1: `_refs/tmp/kc-text/u2/` (dumps), `u2gen/decided.json` (alias table).
- [x] U3 (`d68fcb0999` core, `75792e73ef` facade + properties; variants `_refs/tmp/kernel-config/variants_redact.json`).
      (REDACT-LEAK, -CORRUPTION, -ALGEBRA, LOG-2 percent-encoded, UNS-2 over-mask, TS11).
- [x] U4 agent M = strand B (`4e2c190a3f`; variants `_refs/tmp/kernel-config/variants_migrations.txt`; not wired until U10): `config/migrations.py` pure ladder + `tests/property/test_core_config_migrations.py`
      (CFG-MIGRATION) + differential vs baseline `migrate_config`.
- [x] U5 me (`1bfa0efaf4`; `envvars.py` moved to U10, it is facade data): schema extraction: `table.py`, `envvars.py`, `schema.py` generated once from
      `DEFAULT_CONFIG` / `OPTIONAL_ENV_VARS` + comments, then hand-kept. Check: `defaults()` ==
      baseline `DEFAULT_CONFIG` (differential), example file leaves agree with the table.
- [x] U6 me (`1bfa0efaf4`): `config/yaml.py`. Property tests CFG-NOOP-SAVE (byte identity, comments kept, typed
      round trip of every scalar incl. NEL) and CFG-SCALAR-COERCION.
- [x] U7 me (`57d03897e7`): `config/env.py`. Property test ENV-ROUNDTRIP (`${..}` written literal, read literal).
- [x] U8 me (`57d03897e7`): `config/layers.py` (`Config`). Differential: merged view == baseline `load_config()`.
- [x] U9 me (`57d03897e7`): `config/store.py`. Property tests CFG-LOST-UPDATE
      (real processes), CFG-BLANK-READ-CLOBBER (fault-injected reads), SECRET-ROUTING.
- [x] U5b (`8c4616152d`): `config_defaults.DEFAULT_CONFIG` derived from the table (2,700 lines gone).
- [~] U10a (`039d83eb66`, strand C): config.yaml writers on `Document`/`ConfigStore`, `save_config` rebase.
- [x] U10b child (`b9290046e1`; follow-ups `0425b1c170`): `migrate_config` runs `hermes_core.config.migrations`; owns `hermes_cli/config_migrations*.py`, `migrate_config`/`_persist_migration` in `config.py`, migration tests.
- [x] U11a (`bcd44f9bb0`): `config set` scalars typed by `schema.parse_value` (CFG-SCALAR-COERCION wired); set differential `ef4361938e`.
- [ ] U10c NOT DONE: `.env` writers on `EnvFile` (tried in run 2: EnvFile drops a BOM and re-encodes a Latin-1 file, so untouched bytes change; needs codec/BOM kept in `EnvFile` first); `load_config` layers via `layers`; `dotenv_parser`/`env_loader` still python-dotenv.
- [ ] U10 me: facades: `hermes_cli/config.py` core read/write/env functions, `hermes_yaml`,
      `config_defaults`, `config_migrations*`, `dotenv_parser`, `profile_env` delegate; dead
      modules deleted; old tests for deleted modules deleted.
- [ ] U11 me: `hermes config show|get|set|unset|path|env-path|check|migrate` on the store;
      `tests/differential/test_config_cli_diff.py` (generated docs + set ops, both trees).
- [x] U12 (run 2): gate at `bc7a08b581`: property tests 135 pass; ruff clean; ty residue only in untouched lines
      (agent/redact_browser_input.py 5, utils/files.py:411, config.py:2468/3365; base had 18 in those files);
      contract check: all sections PASS except db/home `kanban.db` (harness race: the idle gateway's kanban
      dispatcher writes it ~2.5 s after the warm turn in BOTH trees, measured 9.98 s vs 10.23 s; whether the
      capture sees it depends on how long the warm commands take; first run in a fresh worktree home pays a
      git/network source check). Perf: `ConfigStore.load` fresh process 30.2 ms vs baseline `load_config`
      63.1 ms; facade `load_config` 74.6 ms (+11.5: kernel modules imported beside the old pipeline).
      Lines (my paths) 18,964 -> 19,080 (`_refs/tmp/kernel-config/locpaths.py`).
- [x] `bc7a08b581` rebase: leaf-level when the other writer replaced a section (property counterexample).
- [x] `054fb12056` merged rewrite/first-principles (utils/files.py comment-only conflict). Gate there: contract check PASS (all 5 sections), tests/property 247 pass, facade names 314/314 resolve, ruff clean. BRANCH READY TO MERGE.

## Contracts and how each is tested

| Contract | Test |
|---|---|
| schema: every key/default/type, `_config_version` 57 | differential `defaults()` vs baseline `DEFAULT_CONFIG` |
| v12..v57 importer | differential migrate over generated old docs; property idempotence |
| config.yaml behaviour / .env secrets only | SECRET-ROUTING property; differential `config set` |
| comments + unknown keys preserved on write | CFG-NOOP-SAVE property (comments kept, untouched bytes kept) |
| `hermes config ...` outputs | contract check (show/check/path/env-path) + differential get/set/unset/migrate |
| `${VAR}` / `${env:VAR}` interpolation, no `:-default` | differential load with env |
| managed overlay wins at the leaf | integration test with a temp managed dir |
| `HERMES_REDACT_SECRETS` fixed for the session | integration: change env/config after boot, policy unchanged |

## Bug classes encoded (tests/property/test_core_*.py)

CFG-LOST-UPDATE, CFG-BLANK-READ-CLOBBER, CFG-NOOP-SAVE, CFG-SCALAR-COERCION, CFG-MIGRATION,
ENV-ROUNDTRIP, SECRET-ROUTING, URL-IDENTITY, PROVIDER-ALIAS, REDACT-LEAK, REDACT-CORRUPTION,
REDACT-ALGEBRA, LOG-2 (percent-encoded secrets), UNS-2 (over-masking), UNS-3 (strip_ansi), GD-01
(splitter), TS11 (redact before cap).

## Decisions

- D1 Writes are span patches on the user's text (`Document`), never a re-emit of the whole file:
  untouched bytes cannot change, so no-op identity and comment survival hold by construction and
  the ruamel round-trip emitter (and its patch pile in `hermes_yaml.py`) goes.
- D2 `save_config(dict)` facade = three-way merge: diff(base the caller loaded, caller's dict) applied
  to the current file under the lock. A dict from `load_config()` carries its base; others diff
  against the current file. So the facade stops losing concurrent edits too.
- D3 Typing on load (refined): mapping keys are always their text; a plain int/float scalar keeps
  its source text where `schema.kind(path)` is `TEXT` (table fields marked TEXT: ids, keys, URLs,
  models; outside the table, leaves named like credentials or endpoint ids); everything else keeps
  its YAML 1.1 meaning (consumers rely on `on`, `yes`). A scalar YAML resolves but cannot construct
  (`._`, `2024-13-45`) reads as its text instead of failing the whole file. `config set` types by
  `schema.parse_value`: TEXT/STR verbatim, numeric/bool by kind, otherwise a lossless guess.
- D4 The example file stays hand-written prose (99 leaves); a test checks its values agree with the
  table. Generating its 2,475 lines of prose from the table is a content port, not done here.
- D5 Redaction policy is a value fixed at boot and passed to `Redactor`; no import-time env snapshot.
- D6 The remote config backend seam (`config_backend.py` protocol + `plugins/config_backends/remote`)
  is kept: the store's file layer is the default backend.
- D7 `hermes_core/__init__.py` is created here as a docstring; on merge with `rw/kernel` the kernel's
  version wins plus the config lines. (Merged `0e4a168dd3`: kernel's taken; config lines added at U12.)

- D8 Secret routing: a literal value written at a path where `schema.is_secret(path)` (table leaves
  flagged secret + `providers.*`, `custom_providers.*`, `fallback_*`, `platforms.*.token/extra`
  patterns) goes to `.env` and the YAML gets `${NAME}`; the five established api_key names stay,
  other paths get `HERMES_SECRET_<SLUG>_<HASH8>`. A redaction mask is never persisted.
- D9 `Document` edits never grow or replace a list on a path (old #17876 class); `delete` leaves an
  emptied mapping as `{}` (the CLI's `unset` prunes empty parents itself, as before).
- D10 config.yaml gets a lock it never had: `FileLock.beside(config.yaml)` = `config.yaml.lock`.
  `.env` keeps `.env.lock`, the old writer's lock file, so an old and a new process exclude each other.

## Public API (what other leads code against; as committed)

| Module | API |
|---|---|
| `hermes_core.config.schema` | `CONFIG_VERSION`, `Kind`, `Field`, `field(path)`, `kind(path)`, `fields()`, `is_section(path)`, `defaults()`, `is_secret(path)`, `secret_env_name(path)`, `parse_value(path, text)`, `guess_scalar(text)`, `parse_number(text, kind)` |
| `hermes_core.config.yaml` | `parse(text)`, `typed(path, v)`, `render(data)`, `render_scalar(v)`, `same(a, b)`, `Document(text)` (`.data`, `.text`, `.get/.set/.delete/.replace/.append_comments`), `YamlError`, `NotAMapping` |
| `hermes_core.config.env` | `EnvFile(text)`/`.parse(raw)` (`.get/.raw/.resolve(env)/.set/.delete/.render/.assignments`), `quote`, `decode` |
| `hermes_core.config.layers` | `merge`, `canonical`, `expand(tree, lookup)`, `refs`, `overlay`, `user_layer`, `effective(user, lookup=, managed=)`, `get`, `rebase(base, new, current)`, `is_reference` |
| `hermes_core.config.store` | `ConfigStore(root)`/`.file(path)`: `load(lookup=)->Config`, `user()`, `document()`, `update(change)`, `set/delete(path)`, `env()`, `update_env(change)`, `set_secret/delete_secret`; `Config.get/.to_dict`; `Unreadable`; `read_tree(path)` |
| `hermes_core.config.migrations` | `migrate(raw, Context, target=)->Migrated`, `Context`, effects `ClearEnv/RemoveEnvIfEquals/StripSoulProtocol/MakeDir`, `SUPPORT_FLOOR` |
| `hermes_core.endpoint` | `Endpoint.parse(text)` (`.url/.request_url/.origin/.is_loopback`), `ProviderId.parse(text, table=ALIASES)`, `AliasTable.with_aliases`, `ALIASES` |
| `hermes_core.text` | `strip_ansi`, `sanitize_display_text`, `strip_unicode_tags(_deep)`, `strip_tool_metadata_text`, `utf16_len`, `split_message(text, limit, len_fn=)` |
| `hermes_core.redact` | `Redactor(policy, exact_secrets, patterns=)` (`.redact(text, Mode)->Redacted`, `.stream(Mode)`, `.walk`), `Mode`, `Source`, `RedactPolicy`, `Redacted`, `cap(Redacted, limit)`, `mask_secret`, `is_secret_field_name` |

## Facade kept for other subsystems

See `kernel-config-facade.txt` (314 names). Filled in per module as the facades land.

## Outside my paths

- `hermes_cli/main.py`: `fix_launch_policy()` after the redact_secrets bridge (`75792e73ef`).
- `tests/gateway/test_tui_approval_redaction.py`, `tests/monitoring/test_export_redaction.py` (`75792e73ef`).

- `pyproject.toml` (`hermes_core`, `hermes_core.*` in packages.find).
- `hermes_core/fs.py` (kernel's): `atomic_write` sets the mode after the writes/chown (setgid was cleared), `039d83eb66`.

## Misaligned behavior fixed

(filled as units land)

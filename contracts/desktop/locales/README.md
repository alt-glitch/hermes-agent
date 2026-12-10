# Desktop copy: `main`'s golden dump

`main.tsv.gz` is every user-visible desktop string `main` renders, one row per
key, locale, shell and argument set, sorted:

    key <TAB> locale <TAB> shell <TAB> args-json <TAB> rendered-json

- Sources, read from `main`'s own modules: the base catalog of the 9 bundled
  locales, the portal shell's wording overlay (`i18n/redesign/*`), the 32
  feature-local copy tables (`features.*`), and the Bot Mode and kanban plugin
  bundles (`plugins.hermesBots.*`, `plugins.kanban.*`), each resolved the way
  `main` resolves it, English fallback and overlay precedence included.
- `shell` is `classic` or `portal`. `args-json` is `-` for a plain string or
  list; for a function it holds the named arguments it was called with: every
  number class (`0 1 2 3 4 5 11 21 22 25 101 1.5`), a word and `''`, both
  booleans, each literal of a union or compared in the code, and `null` or a
  missing argument where the type allows them.
- Each row renders as `main` renders on a system whose locale is the row's
  locale. This only matters for `count.toLocaleString()` with no locale.
- Keys are the new catalog's keys. A labeled tuple becomes `<key>.title` and
  `<key>.description`. The entries in
  `scripts/contracts/desktop-locales/composed.ts` take a new shape:
  `sidebar.projects.branchOff` is one message with a `{branch}` slot, and
  three entries get a derived argument.
- `ko` and `pt` rows cover only `features.modelPicker`, the one surface `main`
  ships in those languages.

## Commands (repo root, bun 1.4)

`main`'s app must be in a copy with its dependencies installed (`MAIN_ROOT` in
`scripts/contracts/desktop-locales/shared.ts`).

    bun --no-install scripts/contracts/desktop-locales/dump-main.ts contracts/desktop/locales/main.tsv.gz
    bun --no-install scripts/contracts/desktop-locales/dump-new.ts contracts/desktop/locales/main.tsv.gz /tmp/desktop-locales-new.tsv
    bun --no-install scripts/contracts/desktop-locales/diff.ts contracts/desktop/locales/main.tsv.gz /tmp/desktop-locales-new.tsv
    diff <(gunzip -c contracts/desktop/locales/main.tsv.gz) /tmp/desktop-locales-new.tsv
    bun --no-install scripts/contracts/desktop-locales/check.ts
    bun --no-install scripts/contracts/desktop-locales/keys.ts --check

`dump-main` is deterministic. `dump-new` needs only the locale files and the
golden file (it reuses the golden argument sets). `extract.ts` is the one-time
migration that wrote `apps/desktop/locales/*.json` from `main`. It is
idempotent, and the diff above is its proof.

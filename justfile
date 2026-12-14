# Developer commands for the JavaScript workspace. Python commands live with the Python tooling.
# Caches and the pnpm store follow XDG_CACHE_HOME / PNPM_STORE_DIR when they are set.

mod desktop 'apps/desktop'
mod tui 'apps/tui'
mod setup 'apps/setup'

bin := justfile_directory() / 'node_modules/.bin'

# Install every workspace package from the lockfile (pnpm keeps the release-age gate).
install:
    pnpm install --frozen-lockfile {{ if env('PNPM_STORE_DIR', '') != '' { '--store-dir ' + env('PNPM_STORE_DIR') } else { '' } }}
    # Electron 44 fetches its binary on first use, not at install: fetch it now (ELECTRON_CACHE).
    cd apps/desktop/node_modules/electron && node install.js

# Type-check, lint, check formatting and run the property and integration tests.
check: typecheck lint fmt-check types boundaries slop
    just desktop test
    just tui test
    bun --no-install test apps/tern/tests
    bun --no-install apps/tern/build.ts --check

# What an auditor runs from a fresh clone (AUDIT.md): the Python and TypeScript static checks and every formal model.
audit *args:
    @scripts/audit/run.sh {{ args }}

typecheck:
    {{ bin }}/tsrs -p apps/desktop/tsconfig.json
    {{ bin }}/tsrs -p apps/desktop/src/tsconfig.json
    {{ bin }}/tsrs -p apps/desktop/judge/tsconfig.json
    {{ bin }}/tsrs -p apps/tui/tsconfig.json
    {{ bin }}/tsrs -p apps/tern/tsconfig.json
    {{ bin }}/tsrs -p apps/setup/tsconfig.json
    {{ bin }}/tsrs -p packages/terminal-model/tsconfig.json
    {{ bin }}/tsrs -p scripts/lint/tsconfig.json

lint:
    {{ bin }}/oxlint -c .oxlintrc.json --type-aware --deny-warnings apps packages

# Python package boundaries: no import past another package's __all__, none up ARCHITECTURE.md's layers.
boundaries:
    .venv/bin/python scripts/lint/boundaries.py

# The operator's slop kinds per package (imports in functions, module paths in strings, swallowing excepts,
# unowned threads, environment reads above the kernel, module state, ruff, sleeps in tests): none may grow.
slop:
    .venv/bin/python scripts/lint/slop.py --check

# Casts, untyped records and the other counts of the type rules (notes/plans/types-ts.md): none may grow.
types:
    bun --no-install scripts/lint/ts_types.ts

fmt:
    {{ bin }}/oxfmt apps

fmt-check:
    {{ bin }}/oxfmt --check apps

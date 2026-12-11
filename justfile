# Developer commands for the JavaScript workspace. Python commands live with the Python tooling.
# Caches and the pnpm store follow XDG_CACHE_HOME / PNPM_STORE_DIR when they are set.

mod desktop 'apps/desktop'
mod tui 'apps/tui'

bin := justfile_directory() / 'node_modules/.bin'

# Install every workspace package from the lockfile (pnpm keeps the release-age gate).
install:
    pnpm install --frozen-lockfile {{ if env('PNPM_STORE_DIR', '') != '' { '--store-dir ' + env('PNPM_STORE_DIR') } else { '' } }}
    # Electron 44 fetches its binary on first use, not at install: fetch it now (ELECTRON_CACHE).
    cd apps/desktop/node_modules/electron && node install.js

# Type-check, lint, check formatting and run the property and integration tests.
check: typecheck lint fmt-check
    just desktop test
    just tui test

typecheck:
    {{ bin }}/tsrs -p apps/desktop/tsconfig.json
    {{ bin }}/tsrs -p apps/desktop/src/tsconfig.json
    {{ bin }}/tsrs -p apps/tui/tsconfig.json

lint:
    {{ bin }}/oxlint -c .oxlintrc.json --deny-warnings apps

fmt:
    {{ bin }}/oxfmt apps

fmt-check:
    {{ bin }}/oxfmt --check apps

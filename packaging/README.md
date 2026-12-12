# packaging

How Hermes gets onto a machine and stays up to date. Every path runs pm (`src/pm`) for the work
itself: tools pinned by url and sha256 in `src/pm/lock.json`, the Python environment as a
generation that is selected only once it is whole. The scripts here find a Python to run pm, get
the code, and put the `hermes` command where users look for it.

| Path | What the user runs | What it does |
|---|---|---|
| `install.sh` | `curl -fsSL https://hermes-agent.nousresearch.com/install.sh \| sh` | Linux, macOS, Termux. Clones into `$HERMES_HOME/hermes-agent` (or moves a clean checkout forward), runs `pm install`, links `~/.local/bin/hermes` (`$PREFIX/bin` on Termux) once it runs, seeds the data directory. A failed pm run puts a moved checkout back. Flags: `--help`. |
| `install.ps1` | `irm https://hermes-agent.nousresearch.com/install.ps1 \| iex` | Windows x64 and ARM64: the same stages; Git from PATH or the pinned Git for Windows; puts `<checkout>\.hermes\bin` on the user PATH. |
| `install.cmd` | `install.cmd [-SkipBrowser ...]` from cmd.exe | Runs `install.ps1` with the same arguments. |
| `activate`, `activate.fish`, `activate.ps1` | `source packaging/activate [--test-extras a,b]` in a checkout | Developer shell: pm makes the checkout current (with the test environment), its env goes into the shell, `hermes` runs this checkout, `deactivate` undoes it. |
| `docker/Dockerfile` | `docker build -f packaging/docker/Dockerfile .`; `docker run -v DIR:/opt/data IMAGE [ARGS]` | The image: a `pm bundle` payload in `/opt/hermes`, data on the `/opt/data` volume, s6-overlay supervising per-profile gateways, `HERMES_UID`/`HERMES_GID` (or `PUID`/`PGID`) remap at boot. |
| `../flake.nix`, `nix/` | `nix run github:NousResearch/hermes-agent`; `nixosModules.default`, `homeManagerModules.default` | Package (uv2nix over `uv.lock`, tools from `lock.json` as data, `pm-<tool>` for each), dev shell, `services.hermes-agent` for NixOS and Home Manager. |
| `termux/build-deb.sh` | release pipeline, on Termux or with `--docker` | The `hermes-agent` .deb for `pkg install hermes-agent`: the bionic payload under `$PREFIX/lib/hermes-agent`, `$PREFIX/bin/hermes`. |
| `bundle/build.sh` | `packaging/bundle/build.sh [--format dmg\|appimage\|tar]` | A self-contained bundle of the checked-out commit: `pm bundle`, then `hdiutil` (dmg) or `appimagetool` (AppImage). |
| `bundle/build.ps1` | `packaging\bundle\build.ps1 [-Combine a.msix,b.msix]` | MSIX for Windows x64 or ARM64 (`makeappx`), and the `.msixbundle` of both. |

## The installers' contract

- **Stages.** `--manifest` prints `{"protocol_version":1,"stages":[...]}`; `--stage NAME --json`
  (or `-Stage NAME -Json`) runs one and ends with `{"ok":...,"stage":...,"skipped":...,"reason":...}`.
  Hermes-Setup drives both scripts this way; `install.sh` accepts the PowerShell spellings.
  Stages: prerequisites, repository, config, python-deps, command, setup, gateway, complete.
- **Desktop from source.** Use `--include-desktop` or `-IncludeDesktop` for a new install. The
  command stage also refreshes an existing Desktop build on repair. It runs the installed
  `hermes desktop --build-only` without opening a window. Make Bun, pnpm and Node available
  for builds. Older callers can select `products` for the command stage or `desktop` to request
  a Desktop build. Only the command stage appears in the manifest.
- **Converging.** A second run downloads nothing, rebuilds nothing, relinks nothing and rewrites
  `.hermes-bootstrap-complete` only when the commit changed.
- **Never half-installed.** The clone lands beside its destination and is renamed into place.
  The repository stage records where it moved the checkout from (`.hermes/install-rollback`);
  python-deps runs pm and the new `hermes --version`, and on failure moves the checkout back. The
  command is linked by renaming a new link over the old one.
- **Pins.** The bootstrap Python's url and sha256 are read from the cloned checkout's
  `src/pm/lock.json`; the file lands in pm's download cache, so pm does not fetch it again. The
  Windows Git pin is needed before there is a checkout, so `install.ps1` carries it in a
  generated block that `tests/integration/test_packaging_pins.py` holds equal to the lock.
- **Target.** `detect_libc_of FILE` in `install.sh` is pm's `libc_of_loader_bytes` rule (first of
  `ld-musl-` / `ld-linux` in the first 64 KiB); `HERMES_INSTALL_LIB=1 . packaging/install.sh`
  defines the functions without running anything.
- **Offline source.** `HERMES_REPO_URL` may be a local repository; `HERMES_INSTALL_SYSTEM_PYTHON=0`
  skips Pythons on PATH and uses the pinned build.

## Not here, and why

- No status-line UI or `logs/install.log`: child output streams as it comes; pm prints one line per package.
- No install telemetry receipt, no signal-handling ladder: an interrupted run leaves either the
  old install or a staged clone, so there is nothing for them to record or repair.
- No stash or hard reset of a checkout with local changes or a diverged branch: the installer
  leaves its code alone and says so; `hermes update` owns those moves.
- The image has no `/usr/bin/tini` shim, no build toolchain and no separately built SQLite: the
  payload's Python carries its own SQLite, and lazy installs are off in the image.
- The Nix modules have no OCI container mode, MCP-server or plugin options; `settings` covers
  config keys (MCP servers included), and the image covers containers.

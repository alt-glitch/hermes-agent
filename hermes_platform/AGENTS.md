# hermes_platform/ — hardware inventory, app requirements, resource lookup

Applies on top of the root `AGENTS.md`.

**Host facts and executable lookup are `hermes_core.platform`'s** (layer 0): OS family, native
architecture (`IsWow64Process2` → `platform.machine()`; never `PROCESSOR_ARCHITECTURE`, it reads
AMD64 under x64-on-ARM64 emulation), WSL/container/Termux, sessions, and `which`/`find`/`Search`,
the one rule for where a program name resolves (no implicit cwd, relative entries against the
child's cwd, absolute answers). `hermes_platform.host.runtime`, `host/__init__` and the
`hermes_core` names re-exported by `host.facts` are import paths kept for existing callers.

What lives here: the hardware inventory (`host/facts.py` CPU, memory, GPUs; `products`, `summary`,
`cuda_driver`, `gpu_adapters`, `darwin_pci`), read from the registry, sysctl, IOKit, procfs or sysfs
and never from the environment, so a hardware recognizer cannot be set from a shell; MCP app
requirements (`declaration.py`, `resolver/app.py`, `resolver/availability.py`); `locate_command`
(`which` plus `known_dirs`); the usable-git guard (`resolver/git.py`); MSIX package paths
(`resolver/windows_package.py`). Facts describe the control host only, never the terminal target
(SSH/container) or the Desktop client.

Lookup never installs, downloads, or starts anything, with one exception: `resolver/git.py` may run
`/usr/bin/xcode-select -p` (macOS only, when the git found is `/usr/bin/git` and `DEVELOPER_DIR` is
unset; bounded at 2 s; a positive answer cached for the process, a negative one for 5 s). Only
Apple's own lookup says whether that stub would open the Command Line Tools dialog.

"""Installers and the platforms each targets (`installers`).

One rule reads both trees, so ids match where the feature is the same:
- script installers (`install.*`, `setup-hermes.*` at the root, in `scripts/` or `packaging/`): `<file>:<os>`.
  A `.ps1`/`.cmd` targets windows. A `.sh` targets each OS named by an arm of a `case "$(uname -s)"` whose
  body does not fail, and Termux when its `TERMUX_VERSION` check does not fail on the next lines.
- desktop packages: `desktop:<os>:<format>`, the `target:` lists of the `mac`/`win`/`linux` blocks of the
  desktop's electron-builder config.
- the setup app: `bootstrap-installer:<target>`, `bundle.targets` of `apps/*/src-tauri/tauri.conf.json`.
- `docker` (a Dockerfile), `docker:compose[:<variant>]` (`docker-compose*.yml` at the root),
  `termux:deb` (a `build[-_]deb.sh` under a `termux` directory),
  `nix:<system>` (`systems` of `flake.nix`), `nix:nixos-module`, `nix:home-manager-module`, `nix:devshell`.
Local build scripts (`build-bundle.*`, `packaging/bundle/`) are not rows: they drive the same package targets.
"""

import json
import re
from pathlib import Path

from rows import Row, Surface, where

SURFACE = "installers"
_OS_WORDS = {"linux": "linux", "darwin": "macos", "mingw": "windows", "msys": "windows", "cygwin": "windows"}
_OS_LABELS = {"linux": "Linux", "macos": "macOS", "windows": "Windows", "termux": "Termux"}
_FAILS = re.compile(r"^\s*(fail\b|exit\s+[1-9]|return\s+1|echo .*unsupported)")
_ARM = re.compile(r"^\s*([^()\s][^()]*)\)(.*)$")


def _row(root: Path, path: Path, line: int, id_: str, label: str) -> Row:
    return Row(SURFACE, id_, label, where(root, path, line))


def _arm_os(pattern: str) -> list[str] | None:
    words = [w.strip().strip("*").strip().lower() for w in pattern.split("|")]
    if not words or any(w and w not in _OS_WORDS for w in words) or not any(words):
        return None
    return [_OS_WORDS[w] for w in words if w]


def _sh_targets(text: str) -> dict[str, int]:
    lines = text.splitlines()
    found: dict[str, int] = {}
    for start, line in enumerate(lines):
        if not re.search(r"case\s+\"?\$\(uname -s", line):
            continue
        depth = 1
        for number in range(start + 1, len(lines)):
            current = lines[number]
            if re.search(r"\bcase\b.*\bin\s*$", current):
                depth += 1
            if re.match(r"^\s*esac\b", current) or re.search(r";;\s*esac\s*$", current):
                depth -= 1
                if depth == 0:
                    break
            match = _ARM.match(current) if depth == 1 else None
            oses = _arm_os(match.group(1)) if match else None
            if match and oses and not _FAILS.match(match.group(2)):
                for os_name in oses:
                    found.setdefault(os_name, number + 1)
    for number, line in enumerate(lines):
        if "TERMUX_VERSION" in line and not line.lstrip().startswith("#"):
            following = lines[number + 1 : number + 3]
            if not any(_FAILS.match(f) for f in following):
                found.setdefault("termux", number + 1)
    return found


def _scripts(root: Path) -> list[Row]:
    rows: list[Row] = []
    for folder in (root, root / "scripts", root / "packaging"):
        for path in sorted(folder.glob("*")):
            if not re.fullmatch(r"(install|setup-hermes)\.(sh|ps1|cmd)", path.name):
                continue
            if path.suffix in (".ps1", ".cmd"):
                rows.append(_row(root, path, 1, f"{path.name}:windows", f"{path.name} on Windows"))
                continue
            for os_name, line in _sh_targets(path.read_text(encoding="utf-8")).items():
                rows.append(_row(root, path, line, f"{path.name}:{os_name}", f"{path.name} on {_OS_LABELS[os_name]}"))
    return rows


def _bracket_text(lines: list[str], start: int) -> str:
    text, depth = "", 0
    for line in lines[start:]:
        segment = line[line.index("target:") :] if not text else line
        text += segment + "\n"
        depth += segment.count("[") - segment.count("]")
        if depth <= 0:
            break
    return text


def _desktop(root: Path) -> list[Row]:
    rows: list[Row] = []
    configs = [*root.glob("apps/desktop/electron-builder.config.*"), *root.glob("apps/desktop/packaging/config.*")]
    for path in configs:
        lines = path.read_text(encoding="utf-8").splitlines()
        block = ""
        for number, line in enumerate(lines):
            head = re.match(r"^\s*(mac|win|linux):\s*\{", line)
            if head:
                block = {"mac": "macos", "win": "windows", "linux": "linux"}[head.group(1)]
            if not block or not re.search(r"\btarget:\s*\[", line):
                continue
            text = _bracket_text(lines, number)
            formats = re.findall(r"target:\s*'([^']+)'", text) or re.findall(r"'([^']+)'", text)
            for fmt in formats:
                rows.append(_row(root, path, number + 1, f"desktop:{block}:{fmt.lower()}",
                                 f"desktop app as {fmt} on {_OS_LABELS[block]}"))
    return rows


def _bootstrap(root: Path) -> list[Row]:
    rows: list[Row] = []
    for path in sorted(root.glob("apps/*/src-tauri/tauri.conf.json")):
        text = path.read_text(encoding="utf-8")
        line = next((n + 1 for n, ln in enumerate(text.splitlines()) if '"targets"' in ln), 1)
        targets = json.loads(text).get("bundle", {}).get("targets", [])
        for target in [targets] if isinstance(targets, str) else targets:
            rows.append(_row(root, path, line, f"bootstrap-installer:{target}",
                             f"setup app ({path.parents[1].name}) as {target}"))
    return rows


def _containers(root: Path) -> list[Row]:
    rows: list[Row] = []
    dockerfile = next((p for p in (root / "Dockerfile", root / "packaging/docker/Dockerfile") if p.is_file()), None)
    if dockerfile:
        rows.append(_row(root, dockerfile, 1, "docker", "Docker image"))
    for path in sorted(root.glob("docker-compose*.yml")):
        variant = path.name.removeprefix("docker-compose").removesuffix(".yml").strip(".")
        rows.append(_row(root, path, 1, ":".join(("docker:compose", variant)).rstrip(":"),
                         f"docker compose ({path.name})"))
    for path in sorted(root.glob("**/termux/build[-_]deb.sh")):
        if "node_modules" not in path.parts:
            rows.append(_row(root, path, 1, "termux:deb", "Termux APT package (pkg install hermes-agent)"))
            break
    return rows


def _nix(root: Path) -> list[Row]:
    flake = root / "flake.nix"
    if not flake.is_file():
        return []
    rows: list[Row] = []
    text = flake.read_text(encoding="utf-8")
    systems = re.search(r"systems\s*=\s*\[([^\]]*)\]", text)
    line = text[: systems.start()].count("\n") + 1 if systems else 1
    for system in re.findall(r'"([^"]+)"', systems.group(1)) if systems else ():
        rows.append(_row(root, flake, line, f"nix:{system}", f"Nix flake package on {system}"))
    sources = [flake, *root.glob("nix/*.nix"), *root.glob("packaging/nix/*.nix")]
    outputs = {"nixosModules": "nix:nixos-module", "homeManagerModules": "nix:home-manager-module",
               "devShells": "nix:devshell"}
    for word, id_ in outputs.items():
        for path in sources:
            hit = next((n + 1 for n, ln in enumerate(path.read_text(encoding="utf-8").splitlines())
                        if re.search(rf"\b{word}\b", ln) and not ln.lstrip().startswith("#")), None)
            if hit:
                rows.append(_row(root, path, hit, id_, f"Nix flake output {word}"))
                break
    return rows


def _rows(root: Path) -> list[Row]:
    rows = [*_scripts(root), *_desktop(root), *_bootstrap(root), *_containers(root), *_nix(root)]
    return list({row.id: row for row in rows}.values())


def main_rows(main: Path) -> list[Row]:
    return _rows(main)


def rewrite_rows(repo: Path) -> list[Row]:
    return _rows(repo)


def owner_of(row: Row) -> str:
    return "desktop" if row.id.startswith("desktop:") else "pm"


# No proofs: tests/integration/test_packaging_* run the rewrite's installers but do not compare them with main.
SURFACES = (Surface(SURFACE, "pm", main_rows, rewrite_rows, owner_of=owner_of),)

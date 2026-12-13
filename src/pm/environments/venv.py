"""Python environments: what a generation is built from, and the build.

A generation's identity is its inputs digest: the locked dependency graph (`uv.lock`), the
project tables of `pyproject.toml` that decide what is installed, the extras and groups chosen,
and the exact interpreter and uv entries. Equal inputs mean nothing to do; a no-op reads two
files and hashes them. The interpreter's ABI (implementation, cache tag, ABI flags, platform,
libc) is recorded in the manifest at build time, and a process only uses a generation built for
its own ABI (PM-12). Every child gets an environment with interpreter-steering variables removed.
"""

import hashlib
import json
import os
import sys
import tomllib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final

from pm.disk.fs import remove_tree
from pm.disk.lease import Lease
from pm.environments.generation import Family, Generation, venv_python
from pm.errors import InstallError

LAYOUT_VERSION: Final = 2
# The same expression as current_abi(), run by the interpreter a generation is built for.
_ABI_PROBE: Final = ("import os, sys, sysconfig\n"
                     "try:\n    libc = (os.confstr('CS_GNU_LIBC_VERSION') or 'none').split()[0]\n"
                     "except (AttributeError, ValueError, OSError):\n    libc = 'none'\n"
                     "print('-'.join((sys.implementation.cache_tag or '', sysconfig.get_config_var('ABIFLAGS') or '', "
                     "sysconfig.get_platform(), libc)))")
_STEERING: Final = ("PYTHON", "VIRTUAL_ENV", "CONDA_PREFIX", "CONDA_DEFAULT_ENV", "__PYVENV_LAUNCHER__")
_UV_KEPT: Final = ("UV_INDEX", "UV_DEFAULT_INDEX", "UV_EXTRA_INDEX_URL", "UV_INDEX_URL", "UV_NATIVE_TLS",
                   "UV_HTTP_TIMEOUT", "UV_CONCURRENT", "UV_INSECURE_HOST", "UV_KEYRING_PROVIDER", "UV_OFFLINE")


def current_abi() -> str:
    """Implementation and cache tag, ABI flags (`t` for free-threaded), platform, libc family."""
    import sysconfig

    try:
        libc = (os.confstr("CS_GNU_LIBC_VERSION") or "none").split()[0]
    except (AttributeError, ValueError, OSError):
        libc = "none"
    return "-".join((sys.implementation.cache_tag or "", sysconfig.get_config_var("ABIFLAGS") or "",
                     sysconfig.get_platform(), libc))


def child_env(environ: Mapping[str, str], *, uv_cache: Path, extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment for uv and interpreter children: the caller's, minus anything that would
    steer an interpreter or uv somewhere else (PM-12)."""
    env = {k: v for k, v in environ.items()
           if not k.startswith(_STEERING) and not (k.startswith("UV_") and not k.startswith(_UV_KEPT))}
    env.update({"UV_CACHE_DIR": str(uv_cache), "UV_PYTHON_DOWNLOADS": "never", "UV_NO_CONFIG": "1",
                "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"})
    env.update(extra or {})
    return env


def project_inputs(checkout: Path) -> bytes:
    """The bytes of what decides the installed graph: uv.lock, and the pyproject tables uv reads."""
    try:
        lock = (checkout / "uv.lock").read_bytes()
        with (checkout / "pyproject.toml").open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise InstallError("venv", f"cannot read the project in {checkout}: {error}") from None
    tables = {"project": data.get("project"), "build-system": data.get("build-system"),
              "tool.uv": data.get("tool", {}).get("uv"), "dependency-groups": data.get("dependency-groups")}
    return hashlib.sha256(lock).digest() + json.dumps(tables, sort_keys=True, default=str).encode()


def inputs_digest(checkout: Path, *, extras: frozenset[str], groups: Sequence[str], python: str, uv: str,
                  requirements: Sequence[str] = (), constraints: Sequence[str] = ()) -> str:
    digest = hashlib.sha256(f"pm-venv-{LAYOUT_VERSION}\0".encode())
    digest.update(project_inputs(checkout) if not requirements else b"requirements\0")
    parts: list[list[str]] = [sorted(extras), list(groups), sorted(requirements), [python, uv]]
    if constraints:
        parts.append(sorted(constraints))
    for part in parts:
        digest.update(json.dumps(part).encode() + b"\0")
    return digest.hexdigest()


def _run(command: list[str], *, env: Mapping[str, str], cwd: Path | None = None, quiet: bool = False) -> str:
    import subprocess

    try:
        result = subprocess.run(command, env=dict(env), cwd=cwd, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=3600, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InstallError("venv", f"could not run {Path(command[0]).name}: {error}") from None
    if result.returncode != 0:
        tail = "\n".join((result.stderr or result.stdout).strip().splitlines()[-15:])
        raise InstallError("venv", f"{Path(command[0]).name} {command[1]} exited {result.returncode}:\n{tail}")
    if not quiet and result.stderr:
        sys.stderr.write(result.stderr)
    return result.stdout


def build(family: Family, lease: Lease, *, python: Path, uv: Path, checkout: Path, inputs: str,
          extras: frozenset[str], groups: Sequence[str], env: Mapping[str, str],
          requirements: Sequence[str] = (), constraints: Sequence[str] = (),
          prepare: Callable[[Path], None] | None = None) -> Generation:
    """Build a new generation into the family and select it. A failure removes the partial tree
    (a kill leaves it to `collect`, which removes never-selected generations at once)."""
    path = family.begin(lease)
    venv = path / "venv"
    try:
        if requirements:
            _run([str(uv), "venv", "--python", str(python), "--no-project", str(venv)], env=env, quiet=True)
            pinned: list[str] = []
            if constraints:  # versions every other package must keep (the environment this one joins)
                (path / "constraints.txt").write_text("\n".join(constraints) + "\n", encoding="utf-8")
                pinned = ["--constraint", str(path / "constraints.txt")]
            _run([str(uv), "pip", "install", "--python", str(venv_python(venv)), *pinned, *requirements], env=env,
                 quiet=True)
        else:
            command = [str(uv), "sync", "--frozen", "--project", str(checkout), "--python", str(python),
                       "--no-progress"]
            command += [arg for extra in sorted(extras) for arg in ("--extra", extra)]
            command += [arg for group in groups for arg in ("--group", group)]
            _run(command, env={**env, "UV_PROJECT_ENVIRONMENT": str(venv)}, cwd=checkout, quiet=True)
        abi = _run([str(venv_python(venv)), "-I", "-c", _ABI_PROBE], env=env, quiet=True).strip()
        if prepare is not None:
            prepare(path)
        manifest = {"schema": 2, "inputs": inputs, "abi": abi, "extras": sorted(extras), "groups": list(groups),
                    "requirements": list(requirements), "python": str(python)}
        if constraints:
            manifest["constraints"] = len(constraints)
        return family.commit(lease, path, manifest)
    except BaseException:
        remove_tree(path)
        raise


def site_packages(venv: Path) -> Path | None:
    if os.name == "nt":
        found = venv / "Lib" / "site-packages"
        return found if found.is_dir() else None
    return next(iter(sorted((venv / "lib").glob("python3*/site-packages"))), None)

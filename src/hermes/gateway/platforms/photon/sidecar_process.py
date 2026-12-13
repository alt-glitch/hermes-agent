"""The Photon sidecar process: where it runs from, its packages, starting it, stopping it.

The sidecar (`sidecar/index.mjs`) is ours: Node, because Photon's Spectrum SDK exists only for
TypeScript. It runs from this package's `sidecar` folder, or `PHOTON_SIDECAR_DIR`, or, when the
install cannot be written and has no packages, a copy under `<home>/photon/sidecar` (where `main`
mirrored it too). Its packages come from the committed lockfile with `npm ci`. It is started with
the project's credentials, a port and a token, and with stdin held open by us: it exits when that
closes, so a gateway that dies hard cannot leave it holding the port.
"""

import asyncio
import contextlib
import logging
import os
import shutil
import subprocess
import sys
import threading
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from hermes.core.secret import Secret
from hermes.gateway.adapter import Fatal
from hermes.gateway.platforms.http_client import Lost, NotSent, Web

log = logging.getLogger("hermes.gateway.platforms.photon")

SOURCE = Path(__file__).parent / "sidecar"
READY_SECONDS = 15.0
NPM_SECONDS = 600.0
CONFIG_EXIT = 78
_FILES = ("index.mjs", "package.json", "package-lock.json", ".npmrc")


@dataclass(frozen=True, slots=True)
class Launch:
    """How to run the sidecar: *env* is its whole environment (the profile's) plus ours."""

    folder: Path
    node: str | None
    npm: str | None
    port: int
    token: Secret
    env: Mapping[str, str] = field(repr=False)
    autostart: bool = True
    mirror: Path | None = None


def folder_for(override: str | None, mirror: Path) -> tuple[Path, Path | None]:
    """Where the sidecar runs: the override as given; the install when it has its packages or can
    be written; else a mirror in the profile's home (refreshed from the install every start)."""
    if override:
        return Path(override), None
    if (SOURCE / "node_modules").is_dir() or os.access(SOURCE, os.W_OK):
        return SOURCE, None
    return mirror, SOURCE


@dataclass
class Sidecar:
    launch: Launch
    proc: subprocess.Popen[bytes] | None = None
    tail: deque[str] = field(default_factory=lambda: deque(maxlen=20))
    web: Web = field(init=False)

    def __post_init__(self) -> None:
        self.web = Web(f"http://127.0.0.1:{self.launch.port}",
                       headers={"X-Hermes-Sidecar-Token": self.launch.token.reveal()}, timeout=30.0)

    def exited(self) -> int | None:
        return self.proc.poll() if self.proc is not None else None

    async def start(self) -> None:
        """Serving, or `Fatal` (no Node, refused credentials, packages that will not install) or
        `ConnectionError` (it died or never answered: starting again may work)."""
        if not self.launch.autostart:
            if not await self._healthy():
                raise ConnectionError(f"no Photon sidecar answers on port {self.launch.port} "
                                      "(PHOTON_SIDECAR_AUTOSTART is off)")
            return
        await self.stop()
        await asyncio.to_thread(prepare, self.launch)
        self.proc = self._spawn()
        threading.Thread(target=self._pump, args=(self.proc,), daemon=True, name="photon-sidecar-log").start()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + READY_SECONDS
        while loop.time() < deadline:
            code = self.exited()
            if code is not None:
                self._died(code)
            if await self._healthy():
                return
            await asyncio.sleep(0.2)
        await self.stop()
        raise ConnectionError(f"the Photon sidecar did not answer within {READY_SECONDS:.0f} s")

    def _spawn(self) -> subprocess.Popen[bytes]:
        launch = self.launch
        env = {**launch.env, "PHOTON_SIDECAR_PORT": str(launch.port), "PHOTON_SIDECAR_BIND": "127.0.0.1",
               "PHOTON_SIDECAR_TOKEN": launch.token.reveal(), "PHOTON_SIDECAR_WATCH_STDIN": "1"}
        try:
            return subprocess.Popen([launch.node or "node", str(launch.folder / "index.mjs")], cwd=launch.folder,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                    start_new_session=sys.platform != "win32")
        except OSError as error:
            raise Fatal(f"node could not be started ({launch.node!r}): {error}. Install Node.js 18+ "
                        "or set PHOTON_NODE_BIN.") from None

    def _pump(self, proc: subprocess.Popen[bytes]) -> None:
        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            self.tail.append(line)
            log.info("[photon-sidecar] %s", line)

    def _died(self, code: int) -> None:
        last = next((line for line in reversed(self.tail) if line.strip()), "")
        self.proc = None
        if code == CONFIG_EXIT:
            raise Fatal(f"Photon refused the project credentials ({last}). Check PHOTON_PROJECT_ID and "
                        "PHOTON_PROJECT_SECRET, or run: hermes photon setup")
        raise ConnectionError(f"the Photon sidecar exited with code {code} before it was ready: {last}")

    async def _healthy(self) -> bool:
        try:
            reply = await self.web.request("POST", "/healthz", json_body={}, timeout=2.0)
        except (NotSent, Lost):
            return False
        if reply.status == 401:
            raise Fatal("the Photon sidecar on this port refused our token (another sidecar holds "
                        f"port {self.launch.port}; set PHOTON_SIDECAR_PORT)")
        return reply.ok

    async def stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None:
            await self.web.aclose()
            return
        if proc.stdin is not None:   # its end-of-input is a stop request by itself
            with contextlib.suppress(OSError):
                proc.stdin.close()
        with contextlib.suppress(NotSent, Lost):
            await self.web.request("POST", "/shutdown", json_body={}, timeout=2.0)
        await self.web.aclose()
        await asyncio.to_thread(_reap, proc)


def _reap(proc: subprocess.Popen[bytes]) -> None:
    for signal_it in (None, proc.terminate, proc.kill):
        if signal_it is not None:
            with contextlib.suppress(OSError):
                signal_it()
        try:
            proc.wait(timeout=3.0)
            return
        except subprocess.TimeoutExpired:
            continue


def prepare(launch: Launch) -> None:
    """What retrying cannot fix, checked before the start; then the packages."""
    if launch.node is None:
        raise Fatal("Node.js is not installed: install Node.js 18+ (`hermes pm install node`) or set PHOTON_NODE_BIN.")
    if launch.mirror is not None:
        launch.folder.mkdir(parents=True, exist_ok=True)
        for name in _FILES:
            with contextlib.suppress(OSError):
                shutil.copyfile(launch.mirror / name, launch.folder / name)
    if not (launch.folder / "index.mjs").is_file():
        raise Fatal(f"the Photon sidecar is missing at {launch.folder / 'index.mjs'}")
    install(launch)


def install(launch: Launch) -> None:
    """`npm ci` from the lockfile when the packages are missing or older than it."""
    folder = launch.folder
    lock, marker = folder / "package-lock.json", folder / "node_modules" / ".package-lock.json"
    with contextlib.suppress(OSError):
        if not lock.exists() or marker.stat().st_mtime >= lock.stat().st_mtime:
            return
    log.info("photon: installing the sidecar's packages (npm ci) in %s", folder)
    try:
        done = subprocess.run([launch.npm or "npm", "ci", "--no-audit", "--no-fund"], cwd=folder, env=dict(launch.env),
                              capture_output=True, text=True, timeout=NPM_SECONDS, check=False,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as error:
        raise Fatal(f"the Photon sidecar's packages could not be installed ({error}); "
                    f"run `npm ci` in {folder}") from None
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip()[-500:]
        raise Fatal(f"`npm ci` failed for the Photon sidecar in {folder}: {detail}")

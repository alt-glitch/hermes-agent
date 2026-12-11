"""Rigs for the hosted sandboxes on their stand-ins (`standins.py`): the rewrite's own modal, daytona
and vercel_sandbox backends run unchanged; only the vendor SDK module (or, for managed Modal, the
gateway's HTTP origin) is the stand-in, and every command lands in a real container."""
from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path

import pytest

from hermes.tools.exec.backends import Backend
from tests.integration.backends import standins
from tests.integration.backends.rigs import IMAGE, Rig


class Installed:
    """A provisioner whose extras are all importable (the stand-in modules are)."""

    def available(self, name: str) -> bool:
        return True

    def supported(self, name: str) -> bool:
        return True

    def ensure(self, name: str) -> None:
        return None


HOSTED = ("modal", "modal_managed", "daytona", "vercel_sandbox")


def _container(backend: Backend, gateway: standins.Gateway | None) -> str:
    sandbox = getattr(backend, "_sandbox", None)
    if gateway is not None:
        return gateway.boxes[str(sandbox)].id
    return str(getattr(sandbox, "container", ""))


def rig(kind: str, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Rig, standins.Wire]:
    wire = standins.Wire(IMAGE)
    gateway: standins.Gateway | None = None
    secrets: dict[str, str] = {}
    if kind == "modal":
        monkeypatch.setitem(sys.modules, "modal", standins.modal_module(wire))
        secrets = {"MODAL_TOKEN_ID": "ak-standin", "MODAL_TOKEN_SECRET": "as-standin"}
        config = f"  modal_mode: direct\n  modal_image: {IMAGE}\n  container_persistent: false\n"
    elif kind == "modal_managed":
        gateway = standins.Gateway(wire)
        secrets = {"MODAL_GATEWAY_URL": gateway.origin, "TOOL_GATEWAY_USER_TOKEN": "nous-standin"}
        config = f"  modal_mode: managed\n  modal_image: {IMAGE}\n  container_persistent: false\n"
    elif kind == "daytona":
        monkeypatch.setitem(sys.modules, "daytona", standins.daytona_module(wire))
        secrets = {"DAYTONA_API_KEY": "dtn-standin"}
        config = f"  daytona_image: {IMAGE}\n  container_persistent: false\n"
    else:
        parent = types.ModuleType("vercel")
        child = standins.vercel_module(wire)
        parent.sandbox = child  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "vercel", parent)
        monkeypatch.setitem(sys.modules, "vercel.sandbox", child)
        secrets = {"VERCEL_TOKEN": "vt-standin", "VERCEL_PROJECT_ID": "prj_standin", "VERCEL_TEAM_ID": "team_standin"}
        config = f"  vercel_image: {IMAGE}\n  container_persistent: false\n"

    def outside(script: str) -> str:
        assert made.current is not None, "no command has run yet"
        done = subprocess.run(["docker", "exec", _container(made.current, gateway), "bash", "-c", script],
                              capture_output=True, text=True, timeout=60, check=False, cwd="/")
        return done.stdout + done.stderr

    def gone(backend: Backend) -> list[str]:
        return [f"sandbox container {box.id[:12]}" for box in wire.boxes if box.alive]

    backend = "modal" if kind.startswith("modal") else kind
    made = Rig(backend, tmp, config, outside, gone=gone, secrets=secrets, packages=Installed())
    if gateway is not None:
        monkeypatch.setattr(made, "teardown", gateway.close, raising=False)
    return made, wire

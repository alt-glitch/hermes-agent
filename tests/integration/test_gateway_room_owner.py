"""Use the Windows account SID for room ownership, including under a non-ASCII account name."""

import subprocess

import pytest

from hermes.gateway.bots import rooms
from hermes.store.rooms import Refused


def test_windows_room_owner_uses_the_system_tool_and_caches_only_success(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    executable = r"C:\Windows\System32\whoami.exe"

    def run(args: list[str], **options: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(args)
        assert options["check"] and options["timeout"] == 5 and options["stdin"] == subprocess.DEVNULL
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, args)
        if len(calls) == 2:
            return subprocess.CompletedProcess(args, 0, b'"S-1-5-18","bad"\r\n')
        return subprocess.CompletedProcess(args, 0, b'"example\\us\xe9r","S-1-5-21-402-104-1001"\r\n')

    monkeypatch.setattr(rooms, "system_tool", {"whoami": executable}.__getitem__)
    monkeypatch.setattr(rooms.subprocess, "run", run)
    rooms._windows_owner.cache_clear()
    try:
        for _ in range(2):
            with pytest.raises(Refused, match="Windows account"):
                rooms._windows_owner()
        for _ in range(2):
            assert rooms._windows_owner() == "sid:S-1-5-21-402-104-1001"
        assert calls == [[executable, "/user", "/fo", "csv", "/nh"]] * 3
    finally:
        rooms._windows_owner.cache_clear()

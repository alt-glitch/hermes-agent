"""Other homes named by the account's Hermes launchers and gateway services.

Read the small installation files only. Never run the launcher, query a service
manager, or enter a folder that would prompt for macOS privacy access.
"""

import os
import re
import shlex
import stat
from collections.abc import Iterator, Mapping
from html import unescape
from pathlib import Path

from hermes.core import fs, paths, platform
from hermes.core.home import account_home

SYSTEM_UNITS = Path("/etc/systemd/system")
_MAX_BYTES = 1 << 20


def check_path(path: Path, env: Mapping[str, str]) -> None:
    """Doubt about a location blocks the offer without opening the location."""
    if str(path).startswith(("//", "\\\\")):
        raise ValueError("Remote installation location")
    if platform.os_family() == "darwin":
        user = account_home(env)
        absolute = Path(os.path.abspath(path))
        if any(absolute.is_relative_to(user / name) for name in
               ("Desktop", "Documents", "Downloads", "Library/Mobile Documents")):
            raise ValueError("Protected installation location")


def _read(file: Path, env: Mapping[str, str]) -> bytes:
    check_path(file, env)
    try:
        info = file.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_BYTES:
            return b""
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(file, flags), "rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                return b""
            data = stream.read(_MAX_BYTES + 1)
            return data if len(data) <= _MAX_BYTES else b""
    except OSError:
        return b""


def _this_account(text: str, system: bool) -> bool:
    users = re.findall(r"^\s*User\s*=\s*(\S+)\s*$", text, flags=re.MULTILINE)
    if not users and not system:
        return True
    if not hasattr(os, "getuid"):
        return False
    account = users[-1] if users else "0"
    uid = os.getuid()
    if account.isdigit():
        return int(account) == uid
    import pwd

    try:
        return pwd.getpwuid(uid).pw_name == account
    except KeyError:
        return False


def _homes(file: Path, env: Mapping[str, str], *, system: bool = False, startup: bool = False) -> Iterator[Path]:
    raw = _read(file, env)
    try:
        text = fs.decode_text(raw, strict=True)
    except UnicodeError:
        return
    if file.suffix == ".service" and not _this_account(text, system):
        return
    values = re.findall(r'HERMES_HOME=([^"\r\n]+)', text)
    values += re.findall(r'Item\("HERMES_HOME"\)\s*=\s*"([^"\r\n]+)"', text)
    values += [unescape(home) for home in re.findall(r"<key>HERMES_HOME</key>\s*<string>([^<]+)</string>", text)]
    for value in values:
        path = Path(paths.expand_user(value.strip(), env))
        if path.is_absolute():
            yield path
    if startup:
        # Startup entries name the script in gateway-service, not its home.
        for name in re.findall(r'"([^"\r\n]+\.(?:vbs|cmd))"', text, re.IGNORECASE):
            script = Path(name)
            if script.is_absolute():
                yield from _homes(script, env)


def _registry_home() -> str:
    if os.name != "nt":
        return ""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            value, _kind = winreg.QueryValueEx(key, "HERMES_HOME")
            return value.strip() if isinstance(value, str) else ""
    except OSError:
        return ""


def _services(env: Mapping[str, str]) -> Iterator[Path]:
    user = account_home(env)
    if platform.os_family() == "win32":
        home = Path(paths.expand_vars(_registry_home(), env, nt=True))
        if home.is_absolute():
            yield home
        roaming = Path(env.get("APPDATA") or user / "AppData/Roaming")
        startup = roaming / "Microsoft/Windows/Start Menu/Programs/Startup"
        check_path(startup, env)
        for entry in startup.glob("Hermes_Gateway*"):
            yield from _homes(entry, env, startup=True)
    elif platform.os_family() == "darwin":
        for agent in (user / "Library/LaunchAgents").glob("ai.hermes.gateway*.plist"):
            yield from _homes(agent, env)
    else:
        folders = [user / ".config/systemd/user"]
        if (xdg := Path(env.get("XDG_CONFIG_HOME", ""))).is_absolute():
            folders.append(xdg / "systemd/user")
        for folder in (*folders, SYSTEM_UNITS):
            for unit in folder.glob("hermes-gateway*.service"):
                yield from _homes(unit, env, system=folder == SYSTEM_UNITS)


def _interpreter(file: Path, raw: bytes) -> Path | None:
    """The interpreter embedded by the managed command wrappers, as data."""
    try:
        if file.suffix.lower() == ".exe":
            # distlib puts the interpreter just before its appended ZIP archive.
            prefix, zipped, _ = raw.partition(b"PK\x03\x04")
            line = prefix.rpartition(b"\0")[2].rstrip(b"\r\n")
            if zipped and line.startswith(b"#!") and line.endswith(b" -I") and b"\n" not in line:
                return Path(line[2:-3].decode().strip('"'))
            return None
        text = raw.decode("utf-8-sig")
        if file.suffix.lower() == ".cmd":
            match = re.search(r'^"([^"\r\n]+)" -I ', text, re.MULTILINE)
            return Path(match[1]) if match else None
        for line in text.splitlines():
            if line.startswith("exec "):
                lexer = shlex.shlex(line[5:], posix=True)
                lexer.whitespace_split = True
                token = lexer.get_token()
                return Path(token) if token else None
    except ValueError:
        return None
    return None


def previous_homes(env: Mapping[str, str]) -> Iterator[Path]:
    yield from _services(env)

    def executable(name: str) -> bool:
        check_path(Path(name), env)
        return platform.is_executable_file(name)

    search = platform.Search.parse(env.get("PATH", ""), env.get("PATHEXT"))
    found = platform.find("hermes", search, None, executable)
    if found:
        file = Path(found).resolve()
        interpreter = _interpreter(file, _read(file, env))
        if interpreter and interpreter.is_absolute():
            for directory in interpreter.parents:
                if directory.name == "tools":
                    yield directory.parent
                    return
        if file.parent.name == "bin" and file.parent.parent.name == ".hermes":
            yield file.parent.parent.parent.parent

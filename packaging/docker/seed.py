"""Seed the container's loopback API key as hermes, using the payload's dotenv parser."""

import os
import secrets
import site
import stat
from pathlib import Path

ROOT = Path("/opt/hermes")
KEY = "API_SERVER_KEY"


def seed(path: Path) -> None:
    from hermes.core import fs
    from hermes.core.config.env import EnvFile

    flags = os.O_NOFOLLOW | os.O_NONBLOCK
    lock = os.open(path.with_name(".env.lock"), os.O_RDWR | os.O_CREAT | flags, 0o600)
    try:
        info = os.fstat(lock)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not fs.try_lock(lock):
            raise ValueError("Cannot lock .env")
        try:
            fd = os.open(path, os.O_RDONLY | flags)
        except FileNotFoundError:
            original = None
            example = ROOT / "repo" / ".env.example"
            raw = example.read_bytes() if example.is_file() else b""
        else:
            with os.fdopen(fd, "rb") as file:
                original = os.fstat(fd)
                if not stat.S_ISREG(original.st_mode) or original.st_nlink != 1:
                    raise ValueError("Expected a private regular file")
                if stat.S_IMODE(original.st_mode) != 0o600:
                    os.fchmod(fd, 0o600)
                    original = os.fstat(fd)
                raw = file.read()
        env = EnvFile.parse(raw)
        before = env.text
        if env.get(KEY):
            if os.environ.get(KEY):
                print("[boot] API_SERVER_KEY is set twice. The saved value in .env wins.")
        elif os.environ.get(KEY):
            # An old empty placeholder would shadow the container setting.
            env.delete(KEY)
        else:
            env.set(KEY, secrets.token_hex(32))
        if original and env.text == before:
            return

        # A host editor need not take our lock.
        try:
            current = path.lstat()
        except FileNotFoundError:
            current = None
        if current is not None:
            if not original or not os.path.samestat(original, current) or original.st_ctime_ns != current.st_ctime_ns:
                raise ValueError("The file changed")
        elif original:
            raise ValueError("The file disappeared")
        fs.atomic_write(path, env.render(), mode=0o600, follow_symlinks=False)
    finally:
        os.close(lock)


if __name__ == "__main__":
    for package in (ROOT / "venv").glob("lib*/**/site-packages"):
        site.addsitedir(str(package))
    try:
        seed(Path(os.environ["HERMES_HOME"]) / ".env")
    except (OSError, ValueError):
        print("[boot] Cannot seed the API key. Check the .env file type and permissions.")

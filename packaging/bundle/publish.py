"""Run the POSIX archiver in private staging and publish a complete package."""

import errno
import fcntl
import os
import secrets
import stat
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import BinaryIO


def recognized(stream: BinaryIO, name: str) -> bool:
    if name.endswith(".deb"):
        # Read the opened file, never the (possibly replaced) output path.
        result = subprocess.run(["dpkg-deb", "--show", "--showformat=${Package}_${Version}_${Architecture}.deb", "-"],
                                stdin=stream, stdout=subprocess.PIPE, check=True)
        return result.stdout == name.encode()
    if name.endswith(".tar.gz"):
        with tarfile.open(fileobj=stream, mode="r:gz") as archive:
            first = archive.next()
            return bool(first and first.isdir() and first.name == "payload")
    if name.endswith(".AppImage"):
        head = stream.read(11)
        return head[:4] == b"\x7fELF" and head[8:11] == b"AI\x02"
    if name.endswith(".dmg"):
        stream.seek(-512, os.SEEK_END)
        return stream.read(4) == b"koly"
    return False


def snapshot(path: Path, *, synced: bool = False) -> tuple[int, ...] | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not recognized(stream, path.name):
            raise OSError(f"expected a regular package file at {path}")
        if synced:
            if path.name.endswith(".deb"):
                # --show alone accepts an archive cut short after the control member.
                stream.seek(0)
                subprocess.run(["dpkg-deb", "--contents", "-"], stdin=stream, stdout=subprocess.DEVNULL, check=True)
            os.fsync(fd)
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def publish(output: Path, command: list[str]) -> None:
    # Keep all publication and cleanup operations relative to the pinned folder,
    # including when its name is replaced while the archive tool runs.
    os.chdir(output.parent)
    target = Path(output.name)
    before = snapshot(target)
    private = Path(f".hermes-build-{secrets.token_hex(12)}")
    private.mkdir(mode=0o700)
    created = private.lstat()
    archive = private / target
    try:
        args = [str(archive) if part == "@archive" else part for part in command]
        subprocess.run(args, check=True)
        staged = snapshot(archive, synced=True)
        # Serialize just the check and rename against another build. Existing
        # readers keep their open file, and a first publication never clobbers.
        fd = os.open(".", os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            if (not os.path.samestat(os.fstat(fd), output.parent.stat())
                    or not os.path.samestat(created, private.lstat())
                    or not staged or snapshot(archive) != staged or snapshot(target) != before):
                raise OSError(f"archive or destination changed during build of {output}")
            if before:
                os.replace(archive, target)
            else:
                os.link(archive, target, follow_symlinks=False)
            try:
                os.fsync(fd)
            except OSError as error:
                if error.errno not in (errno.EINVAL, errno.ENOTSUP):
                    raise
        finally:
            os.close(fd)
    finally:
        if os.path.samestat(created, private.lstat()):
            archive.unlink(missing_ok=True)
            private.rmdir()


if __name__ == "__main__":
    try:
        publish(Path(sys.argv[1]), sys.argv[2:])
    except (OSError, subprocess.CalledProcessError, tarfile.TarError) as error:
        sys.exit(f"build: {error}")

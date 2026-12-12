"""The host this interpreter runs on, and where a program name resolves.

- Host facts: `os_family`, `machine_name`, `process_arch`, `native_arch`, `is_wsl`,
  `is_container`/`container_in`, `is_termux`, `windows_session_id`, `interactive_session`. They
  are read from the kernel (procfs, sysctl, Win32 calls), never from a subprocess; a fact that
  cannot change while the process lives is read once. `read_host_text` and `sysctl` are the two
  readers, shared with the hardware inventory a layer up.
- Executable lookup: `Search` is the one parser of PATH and PATHEXT, `find` the one lookup rule
  (a pure function of the name, the search, the child's cwd and a filesystem view), `which` that
  rule over the real filesystem, `system_tool` a Windows system-directory program by absolute path.

The lookup rule is the same on every OS, at every call site and on every Python version:

- The current directory Windows searches before PATH is never searched. Hermes' cwd is the
  repository it works in, which anyone who can commit to it controls; a planted `git.exe` there
  would run as the user (Python 3.12's `NoDefaultCurrentDirectoryInExePath` semantics).
- A `.` entry names the cwd because PATH asked for it. POSIX spells `.` as an empty entry too;
  on Windows an empty entry (a trailing `;` is common) is a gap, as PowerShell and Go read it.
- A relative entry resolves against the cwd the child will run in, not this process's: POSIX
  `exec` walks PATH after `chdir`.
- The answer is absolute, so a spawn of it never searches again.
"""

import functools
import ntpath
import os
import posixpath
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from hermes.core.home import Home

_NT: Final = os.name == "nt"

# --- readers -------------------------------------------------------------------------------


def read_host_text(path: str, limit: int = 65536) -> str:
    """A kernel or system text file (procfs, sysfs, /etc), at most *limit* characters; "" when it
    cannot be read. These files vanish, deny access or sit on other OSes as a matter of course."""
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


def managed_system(home: Home, environ: Mapping[str, str]) -> str | None:
    marker: str | None = environ.get("HERMES_MANAGED", "").strip().lower() or None
    if marker is None and os.path.exists(home / ".managed"):
        marker = read_host_text(str(home / ".managed")).strip().lower()
    if marker is None or marker in ("brew", "homebrew", "false", "0", "no", "off"):
        return None
    return "nixos" if marker in ("", "true", "1", "yes") else marker


def sysctl(name: bytes) -> bytes | None:
    """macOS/BSD `sysctlbyname` value as raw bytes; None when the name does not exist here."""
    try:
        import ctypes.util

        libc = ctypes.CDLL(ctypes.util.find_library("c"))
        read = libc.sysctlbyname
    except (ImportError, AttributeError, OSError):
        return None
    size = ctypes.c_size_t(0)
    if read(name, None, ctypes.byref(size), None, 0) != 0:
        return None
    buffer = ctypes.create_string_buffer(size.value)
    if read(name, buffer, ctypes.byref(size), None, 0) != 0:
        return None
    return buffer.raw[: size.value]


# --- OS and architecture -------------------------------------------------------------------

_ARCH_NAMES: Final = {
    "amd64": "amd64", "x86_64": "amd64", "x64": "amd64",
    "arm64": "arm64", "aarch64": "arm64",
    "x86": "x86", "i386": "x86", "i686": "x86",
}
_IMAGE_FILE_MACHINE: Final = {0x8664: "amd64", 0xAA64: "arm64", 0x014C: "x86"}
# The interpreter's own build: on Windows `platform.machine()` names the native machine even
# inside an x64 process emulated on arm64.
_WINDOWS_BUILD_ARCH: Final = {"win-amd64": "amd64", "win-arm64": "arm64", "win32": "x86"}


def os_family() -> str:
    """`sys.platform`: `linux`, `darwin`, `win32`, ..."""
    return sys.platform


@functools.cache
def machine_name() -> str:
    """The machine the OS reports, lowercased (`aarch64`, `x86_64`, `riscv64`)."""
    import platform

    return platform.machine().strip().lower()


def _normalize_arch(raw: str | None) -> str:
    """`amd64`, `arm64`, `x86`, or `unknown`."""
    return _ARCH_NAMES.get((raw or "").strip().lower(), "unknown")


@functools.cache
def process_arch() -> str:
    """The architecture this Python process runs as."""
    if sys.platform == "win32":
        import sysconfig

        return _WINDOWS_BUILD_ARCH.get(sysconfig.get_platform(), "unknown")
    return _normalize_arch(machine_name())


@functools.cache
def native_arch() -> str:
    """The machine's architecture even when this process is emulated (x64 on arm64 Windows,
    Rosetta). Never `PROCESSOR_ARCHITECTURE`: it reads AMD64 under emulation."""
    if sys.platform == "win32":
        return _IMAGE_FILE_MACHINE.get(_wow64_native_machine() or 0) or _normalize_arch(machine_name())
    translated = sys.platform == "darwin" and process_arch() == "amd64" and sysctl(b"sysctl.proc_translated")
    return "arm64" if translated and int.from_bytes(translated, sys.byteorder) == 1 else process_arch()


def _wow64_native_machine() -> int | None:
    """`IsWow64Process2`'s native machine; None off Windows, before Windows 10 1709, or when the call fails."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        probe = kernel32.IsWow64Process2
    except (OSError, AttributeError):
        return None
    # ctypes otherwise truncates the HANDLE pseudo-handle to c_int.
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.argtypes = []
    probe.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.USHORT), ctypes.POINTER(wintypes.USHORT)]
    probe.restype = wintypes.BOOL
    process_machine, native_machine = wintypes.USHORT(0), wintypes.USHORT(0)
    if not probe(kernel32.GetCurrentProcess(), ctypes.byref(process_machine), ctypes.byref(native_machine)):
        return None
    return native_machine.value or None


# --- runtime environment -------------------------------------------------------------------


def is_termux(environ: Mapping[str, str] | None = None) -> bool:
    """Whether a process with *environ* (default: this one's) runs inside Termux."""
    environ = os.environ if environ is None else environ
    return bool(environ.get("TERMUX_VERSION")) or "com.termux/files/usr" in environ.get("PREFIX", "")


@functools.cache
def is_wsl() -> bool:
    """Whether this kernel is WSL's (both WSL 1 `Microsoft` and WSL 2 `microsoft-standard`)."""
    return "microsoft" in read_host_text("/proc/version").lower()


_CGROUP_MARKERS: Final = ("docker", "podman", "/lxc/", "kubepods", "containerd", "crio")
_ROOT_MOUNT_MARKERS: Final = ("kubepods", "containerd", "crio")


def container_in(environ: Mapping[str, str], exists: Callable[[str], bool] = os.path.exists,
                 read: Callable[[str], str] = read_host_text) -> bool:
    """Whether a process with *environ*, on the host whose files *exists* and *read* see, runs in
    a container. Uncached: a caller can keep variables published after start-up (a home's `.env`)
    out of the answer."""
    if environ.get("KUBERNETES_SERVICE_HOST") or exists("/.dockerenv") or exists("/run/.containerenv"):
        return True
    if any(marker in read("/proc/1/cgroup") for marker in _CGROUP_MARKERS):
        return True
    # Under cgroup v2 a host that runs containers lists their mounts too; only the mount at `/`
    # (field 5 of mountinfo) says whether this process is inside one (#58135).
    return any(len(fields := line.split()) >= 5 and fields[4] == "/" and any(m in line for m in _ROOT_MOUNT_MARKERS)
               for line in read("/proc/self/mountinfo").splitlines())


@functools.cache
def is_container() -> bool:
    """`container_in` for this process, read once."""
    return container_in(os.environ)


# --- sessions ------------------------------------------------------------------------------


def windows_session_id() -> int | None:
    """This process's Windows session id; None off Windows or when it cannot be read. Session 0
    holds services and Win32-OpenSSH logins, never a user's desktop."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        session_id = wintypes.DWORD()
        if not kernel32.ProcessIdToSessionId(kernel32.GetCurrentProcessId(), ctypes.byref(session_id)):
            return None
    except (OSError, AttributeError):
        return None
    return session_id.value


def interactive_session() -> bool:
    """Whether this process can reach an interactive user session (a desktop or a login seat)."""
    if sys.platform == "win32":
        import ctypes

        session_id = windows_session_id()
        if not session_id:
            return False
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        active = kernel32.WTSGetActiveConsoleSessionId()
        return (active != 0xFFFFFFFF and active == session_id) or bool(kernel32.GetProcessWindowStation())
    if sys.platform.startswith("linux"):
        session = read_host_text("/proc/self/sessionid", 64).strip()
        runtime = f"/run/user/{os.getuid()}"  # windows-footgun: ok — Linux branch
        return bool(session and session != "4294967295" and os.path.isdir(runtime))
    return True


# --- executable lookup ---------------------------------------------------------------------

DEFAULT_PATHEXT: Final = ".COM;.EXE;.BAT;.CMD;.VBS;.JS;.WS;.MSC"
# What POSIX `execvp` and `subprocess` search when the environment has no PATH (glibc CS_PATH).
DEFAULT_POSIX_PATH: Final = "/bin:/usr/bin"


def _env_value(environ: Mapping[str, str], key: str, nt: bool) -> str | None:
    """*key* from *environ*; Windows variable names are case-insensitive."""
    if key in environ or not nt:
        return environ.get(key)
    return next((value for name, value in environ.items() if name.upper() == key), None)


@dataclass(frozen=True, slots=True)
class Search:
    """Where a bare program name is looked for: PATH entries in order (a POSIX empty entry is
    stored as `.`, a Windows one is dropped) and, on Windows, the PATHEXT suffixes."""

    entries: tuple[str, ...]
    exts: tuple[str, ...] = ()
    nt: bool = _NT

    @classmethod
    def parse(cls, path: str, pathext: str | None = None, *, nt: bool = _NT) -> Search:
        """A PATH string (`""` searches nothing; `":"` is two cwd entries on POSIX) and a PATHEXT
        string (unset or empty: Windows' default list; ignored off Windows)."""
        if nt:
            exts = tuple(ext.rstrip(".") for ext in (pathext or DEFAULT_PATHEXT).split(";") if ext)
            return cls(tuple(entry for entry in path.split(";") if entry), exts, True)
        return cls(tuple(entry or "." for entry in path.split(":")) if path else (), (), False)

    @classmethod
    def for_child(cls, environ: Mapping[str, str] | None = None, *, parent: Mapping[str, str] | None = None,
                  nt: bool = _NT) -> Search:
        """The search a child spawned with *environ* gets (None: this process's environment).
        Without PATH there, POSIX `execvp` falls back to `/bin:/usr/bin` and Windows `CreateProcess`
        searches the parent's PATH; PATHEXT likewise comes from the parent when the child has none."""
        parent = os.environ if parent is None else parent
        environ = parent if environ is None else environ
        path = _env_value(environ, "PATH", nt)
        if path is None:
            path = (_env_value(parent, "PATH", nt) or "") if nt else DEFAULT_POSIX_PATH
        pathext = (_env_value(environ, "PATHEXT", nt) or _env_value(parent, "PATHEXT", nt)) if nt else None
        return cls.parse(path, pathext, nt=nt)


def _anchored(path: str, nt: bool) -> bool:
    """Whether *path* names one place whatever the cwd (a Windows `\\x` depends on the cwd's drive)."""
    if not nt:
        return path.startswith("/")
    drive, rest = ntpath.splitdrive(path)
    return bool(drive) and rest.startswith(("\\", "/"))


def find(name: str, search: Search, cwd: str | None, is_executable: Callable[[str], bool]) -> str | None:
    """The absolute path a child running in *cwd* executes for *name*, or None.

    A bare name is tried in each entry of *search* in order; a name with a directory part only in
    that directory. Relative entries and directories join onto *cwd* (absolute; None when the
    process has no working directory, which leaves relative entries naming nothing). On Windows
    each directory is tried with the name plus every PATHEXT suffix, the name itself first when
    it already ends in one. *is_executable* is the filesystem view."""
    flavor = ntpath if search.nt else posixpath
    head, tail = flavor.split(name)
    if not tail:
        return None
    names = [tail + ext for ext in search.exts]
    if not search.nt or any(tail.upper().endswith(ext.upper()) for ext in search.exts):
        names.insert(0, tail)
    seen: set[str] = set()
    for entry in (head,) if head else search.entries:
        directory = entry if cwd is None else (cwd if entry == "." else flavor.join(cwd, entry))
        key = flavor.normcase(directory)
        if key in seen or not _anchored(directory, search.nt):
            continue
        seen.add(key)
        for candidate in names:
            path = flavor.join(directory, candidate)
            if is_executable(path):
                return path
    return None


def is_executable_file(path: str) -> bool:
    """A regular file this process may execute (on Windows: any regular file)."""
    return os.path.isfile(path) and os.access(path, os.X_OK)


def which(name: str, search: Search | None = None, *, cwd: str | os.PathLike[str] | None = None) -> str | None:
    """`find` over the real filesystem. *search* defaults to this process's PATH and PATHEXT,
    *cwd* (the child's working directory) to this process's."""
    if cwd is None:
        try:
            base = os.getcwd()
        except FileNotFoundError:  # the working directory was removed under a long-lived process
            base = None
    else:
        base = os.fspath(cwd)
        base = base if os.path.isabs(base) else os.path.join(os.getcwd(), base)
    return find(name, Search.for_child() if search is None else search, base, is_executable_file)


@functools.cache
def system_tool(name: str) -> str:
    """A program at the top of the Windows system directory (`whoami`, `schtasks`) as an absolute
    path, from `GetSystemDirectoryW` (never `%SystemRoot%`, which an environment can carry stale).
    `CreateProcess` would search the application and current directories first, where Git for
    Windows' coreutils or a planted copy can sit. The path comes back whether or not the file
    exists, so a missing tool fails the spawn instead of falling back to a search. Off Windows
    *name* comes back unchanged."""
    if sys.platform != "win32":
        return name
    import ctypes

    buffer = ctypes.create_unicode_buffer(260)
    length = ctypes.WinDLL("kernel32", use_last_error=True).GetSystemDirectoryW(buffer, len(buffer))
    if not 0 < length < len(buffer):
        raise ctypes.WinError(ctypes.get_last_error())
    return ntpath.join(buffer.value, name.lower().removesuffix(".exe") + ".exe")

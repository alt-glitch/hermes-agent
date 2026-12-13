"""The secret names and values Bitwarden Secrets Manager holds for one project, read fresh through `bws`.

`proxy.credential_source: bitwarden` promises that a rotated key reaches the proxy on its next start, so this
read never uses a cache, and a shortfall fails loudly instead of falling back to the host's environment
(unless `proxy.allow_env_fallback`). `bws` gets its access token and an allowlisted environment, never the
provider credentials of the process that runs it; `--` ends its options, so a project id can never read as a
flag. (`hermes secrets bitwarden`, which caches and injects secrets everywhere, is a separate feature.)
"""

import json
import re
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Final, NewType

from hermes.tools.exec.egress.state import EgressError
from pm import InstallError, Layout, ensure_tool, find_tool

_UUID: Final = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_NAME: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ENV_ALLOW: Final = ("PATH", "HOME", "TMPDIR", "TZ", "LANG", "LC_ALL", "LC_CTYPE", "SSL_CERT_DIR", "SSL_CERT_FILE",
                     "SYSTEMROOT", "USERPROFILE", "BWS_SERVER_URL")


ProjectId = NewType("ProjectId", str)


def project(raw: str) -> ProjectId:
    """A Bitwarden project id from config (it goes into `bws`'s argv, so anything but a UUID is refused here)."""
    candidate = raw.strip()
    if not candidate:
        raise EgressError("Bitwarden project_id is empty")
    if not _UUID.match(candidate):
        raise EgressError(f"secrets.bitwarden.project_id {candidate!r} is not a project UUID "
                          "(xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx).  Run `hermes secrets bitwarden setup` to pick a "
                          "project.")
    return ProjectId(candidate)


def _binary(home: Path, environ: Mapping[str, str]) -> Path:
    if found := shutil.which("bws", path=environ.get("PATH")):
        return Path(found)
    layout = Layout.resolve({**environ, "HERMES_HOME": str(home)})
    tool = find_tool(layout, "bws")
    try:
        return tool.executable if tool is not None else ensure_tool(layout, "bws").executable
    except InstallError as error:
        raise EgressError("bws binary not available — auto-install failed and `bws` is not on PATH.  Install "
                          "manually from https://github.com/bitwarden/sdk-sm/releases or re-run "
                          f"`hermes secrets bitwarden setup`. ({error})") from error


def fetch(home: Path, environ: Mapping[str, str], *, access_token: str, project: ProjectId,
          server_url: str = "") -> dict[str, str]:
    """name -> value for every secret of *project* whose name is a valid variable name."""
    if not access_token:
        raise EgressError("Bitwarden access token is empty")
    env = {name: environ[name] for name in _ENV_ALLOW if name in environ}
    env["BWS_ACCESS_TOKEN"] = access_token
    if server_url:
        env["BWS_SERVER_URL"] = server_url
    argv = [str(_binary(home, environ)), "secret", "list", "--output", "json", "--", project]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                              stdin=subprocess.DEVNULL, timeout=60, check=False)
    except subprocess.TimeoutExpired as error:
        raise EgressError("bws timed out after 60s fetching secrets") from error
    except OSError as error:
        raise EgressError(f"could not run bws: {error}") from error
    if done.returncode != 0:
        raise EgressError(f"bws exited {done.returncode}: {(done.stderr or done.stdout).strip()[:200]}")
    try:
        payload = json.loads(done.stdout or "[]")
    except ValueError as error:
        raise EgressError(f"bws returned non-JSON output: {error}") from error
    if not isinstance(payload, list):
        raise EgressError(f"bws returned unexpected shape: {type(payload).__name__}")
    return {item["key"]: item["value"] for item in payload
            if isinstance(item, dict) and isinstance(item.get("key"), str) and isinstance(item.get("value"), str)
            and _NAME.match(item["key"])}

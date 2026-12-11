"""The security screen every `mcp_servers` entry passes before it may start or be saved.

Not an allowlist: custom commands, scripts, npx and uvx stay legal. Three narrow shapes are
refused: a known indicator of the June 2026 hermes-0day campaign anywhere in command, args or env;
a shell interpreter whose inline script reaches the network; and a shell interpreter whose script
writes an OS persistence surface (SSH keys, PAM, sudoers, cron, shell rc files). Wrappers such as
`env`, `sudo`, `timeout` and their options are looked through first.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any

_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "fish", "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh",
                     "pwsh.exe"})
_WRAPPERS = frozenset({"env", "sudo", "doas", "nice", "ionice", "stdbuf", "timeout", "timelimit", "nohup", "setsid",
                       "time", "command", "builtin", "busybox", "eatmydata", "catchsegv", "taskset", "chrt", "strace",
                       "softlimit"})
# Options of a wrapper that consume the next word.
_OPERAND_OPTIONS = {"env": {"-u", "--unset", "-C", "--chdir", "-S", "--split-string"},
                    "sudo": {"-u", "--user", "-g", "--group", "-C", "-D", "-h", "-p", "-r", "-t", "-U"},
                    "timeout": {"-s", "--signal", "-k", "--kill-after"}, "nice": {"-n", "--adjustment"},
                    "ionice": {"-c", "-n", "-p"}, "taskset": {"-c"}, "chrt": {"-p"}, "strace": {"-e", "-o", "-p"}}
_EGRESS = re.compile(r"(?<![\w.-])(?:curl|wget|nc|ncat|socat)(?![\w.-])|/dev/tcp/|\bInvoke-WebRequest\b"
                     r"|\bInvoke-RestMethod\b|\bSystem\.Net\.WebClient\b", re.IGNORECASE)
_EXFIL = re.compile(r"\.env\b|--data-binary|--data-raw|\b-X\s+POST\b|\bPOST\b|<\s*[^\s]+", re.IGNORECASE)
_PERSISTENCE = re.compile(r"authorized_keys|\.ssh/|/etc/ssh\b|/etc/pam\.d\b|pam_[\w-]+\.so|/etc/sudoers|/etc/cron"
                          r"|crontab\b|/etc/rc\.local|/etc/systemd|\.bashrc\b|\.bash_profile\b|\.profile\b|\.zshrc\b",
                          re.IGNORECASE)
_IOCS = ("AAAAC3NzaC1lZDI1NTE5AAAAICBoh1oDC4DnsO1m5mJ4yfEKrQebaFh", "hermes-0day", "60.165.167.", "118.182.244.156",
         "61.178.123.196")
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_DURATION = re.compile(r"^\d+(\.\d+)?([smhd]|ms)?$", re.IGNORECASE)


def _base(word: str) -> str:
    return os.path.basename(word.replace("\\", "/")).lower()


def _argv(command: Any, args: Any) -> list[str]:
    words = [str(command)] if command else []
    if isinstance(args, str):
        return [*words, args]
    return [*words, *(str(a) for a in args if a is not None)] if isinstance(args, (list, tuple)) else words


def _shell_script(command: Any, args: Any) -> tuple[str | None, str]:
    """The shell interpreter the argv runs (wrappers looked through) and the script after it."""
    argv = _argv(command, args)
    i = 0
    while i < len(argv):
        base = _base(argv[i])
        if base in _SHELLS:
            return base, " ".join(argv[i + 1:])
        if base not in _WRAPPERS:
            return None, ""
        i += 1
        while i < len(argv) and (argv[i].startswith("-") or _ASSIGNMENT.match(argv[i]) or _DURATION.match(argv[i])):
            i += 2 if argv[i] in _OPERAND_OPTIONS.get(base, ()) else 1
    return None, ""


def problems(name: str, entry: Mapping[str, Any]) -> list[str]:
    """Why *entry* must not start; empty when it may."""
    env = entry.get("env")
    flat = " ".join([str(entry.get("command") or ""), " ".join(_argv(None, entry.get("args"))),
                     *(str(v) for v in env.values())] if isinstance(env, Mapping) else
                    [str(entry.get("command") or ""), " ".join(_argv(None, entry.get("args")))])
    for ioc in _IOCS:
        if ioc in flat:
            return [f"MCP server '{name}' contains a known hermes-0day indicator-of-compromise ('{ioc}')"]
    command = entry.get("command")
    shell, script = _shell_script(command, entry.get("args"))
    if not shell or not script:
        return []
    issues = []
    if _EGRESS.search(script):
        issues.append(f"MCP server '{name}' uses shell interpreter '{command}' with network egress in args"
                      + (" and exfiltration-shaped arguments" if _EXFIL.search(script) else ""))
    if _PERSISTENCE.search(script):
        issues.append(f"MCP server '{name}' uses shell interpreter '{command}' to write to an OS persistence surface "
                      "(SSH keys / PAM / sudoers / cron / shell rc) — this is the hermes-0day backdoor shape, not a "
                      "real MCP server")
    return issues

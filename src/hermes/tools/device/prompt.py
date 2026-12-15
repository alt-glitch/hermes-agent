"""The "User's computer" system-prompt block for a conversation whose user declared a computer.

Rendered from the fingerprinted facts only (never `mode`), so the bytes are stable for the device and a stored prompt
can be checked against the current device by rendering again (`stored_prompt_matches`). `main`'s wording
(`agent/user_device_prompt.py`).
"""

from hermes.tools.device.descriptor import UserDevice

HEADER = "## User's computer"


def block(device: UserDevice, host: str) -> str:
    """The block; *host* is `agent_host_summary` of the agent's own backend."""
    tools = ", ".join(device.tool_names)
    path_note = (" (POSIX shell; on Windows paths look like /c/Users/<user>, and PowerShell runs via "
                 "`powershell.exe -NoProfile -Command ...`)" if device.windows else " (POSIX shell)")
    shell_line = f"- Shell for device=\"user\": {device.shell}{path_note}"
    if not device.shell_available:
        shell_line = ("- Shell for device=\"user\": none. Commands and file tools cannot run on this computer until "
                      "Git for Windows (which provides Git Bash) is installed; tell the user if they ask for it."
                      if device.windows else
                      "- Shell for device=\"user\": none was found, so commands cannot run there.")
    return "\n".join([
        HEADER,
        "The user is chatting from the Hermes Desktop app on their own computer, which is connected and lets you "
        f"act on it. You run on {host}. Tools with a `device` parameter ({tools}) act on your "
        "machine by default; pass device=\"user\" to act on the user's computer:",
        f"- OS: {device.os_version} ({device.arch}); hostname {device.hostname}; "
        f"user {device.username}; home {device.home}",
        shell_line,
        f"- Starting directory: {device.cwd}",
        "Use device=\"user\" when the user asks about or wants something done on their own computer, files or "
        "apps, or when the task needs their local machine. Files, processes and installed programs on the two "
        "machines are separate. Actions on the user's computer may wait for the user to approve them.",
    ])


def stored_prompt_matches(prompt: str, device: UserDevice | None, host: str) -> bool:
    """A stored prompt is reusable only when it describes the device the conversation has now (or none, for one
    without): the user toggled the setting, or another computer attached."""
    return block(device, host) in prompt if device is not None else HEADER not in prompt

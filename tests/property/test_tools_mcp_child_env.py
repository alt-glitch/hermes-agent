"""TS12 for stdio MCP servers: no credential Hermes reads reaches a server unless its entry grants it.

The credential names and their spelling variants are the ones the terminal's TS12 test draws
(`test_tools_exec_child_env`): the secret rows of the settings table, the provider key names, the
backends' tokens. `stdio_env` is exactly what `Connection` hands the spawn primitive. Baseline: `main`
builds MCP children from an allowlist too and the counterexample (`ANTHROPIC_AUTH_TOKEN`) reached
only terminal children there; it stays the first `@example` so the MCP allowlist can never widen
into the same hole. The integration test `test_stdio_child_env_is_an_allowlist` runs a real server.
"""

from hypothesis import example, given, settings
from hypothesis import strategies as st
from tests.property.test_tools_exec_child_env import BENIGN, _is_credential, credential_names

from hermes.core.platform import Search, find
from hermes.tools.mcp.client.environment import stdio_env

VALUES = st.text("abcxyz0129", min_size=1, max_size=12)


@settings(max_examples=400, deadline=None)
@given(st.dictionaries(st.one_of(credential_names, st.sampled_from(BENIGN)), VALUES, max_size=25),
       st.dictionaries(credential_names, VALUES, max_size=3))
@example({"ANTHROPIC_AUTH_TOKEN": "sk-ant-oat01-x", "PATH": "/usr/bin"}, {})
@example({"OPENAI_API_KEY": "sk-x", "HOME": "/home/u"}, {"GITHUB_TOKEN": "ghp_granted"})
def test_only_granted_credentials_reach_the_server(environ: dict[str, str], granted: dict[str, str]) -> None:
    env = stdio_env(environ, granted)
    leaked = {name for name in env if _is_credential(name) and name not in granted}
    assert not leaked
    assert all(env[name] == value for name, value in granted.items())
    for name in ("PATH", "HOME", "LANG", "LC_ALL", "TERM"):
        if name in environ:
            assert env[name] == environ[name]


def test_an_empty_windows_path_entry_does_not_find_a_server_in_the_working_directory() -> None:
    """main 40f827fa83: an MCP stdio command is looked up on the child's PATH; on Windows an empty entry (a
    trailing or doubled `;`) is a gap, not the working directory, while an explicit `.` stays the user's choice."""
    planted = "C:\\work\\server.EXE"
    present = lambda path: path.upper() == planted.upper()  # noqa: E731
    gap = Search.parse("C:\\bin;;C:\\tools;", ".EXE", nt=True)
    assert find("server", gap, "C:\\work", present) is None
    chosen = Search.parse("C:\\bin;.;C:\\tools", ".EXE", nt=True)
    assert (find("server", chosen, "C:\\work", present) or "").upper() == planted.upper()

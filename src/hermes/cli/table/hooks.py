"""`hermes hooks`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class Test(Args):
    event: Annotated[str, A('event', help='Hook event name (e.g. pre_tool_call, pre_llm_call, subagent_stop)')]
    for_tool: Annotated[str | None, A('--for-tool', help='Only fire hooks whose matcher matches this tool name (used for pre_tool_call / post_tool_call)')]
    payload_file: Annotated[str | None, A('--payload-file', help='Path to a JSON file whose contents are merged into the synthetic payload before execution')]


class Revoke(Args):
    command: Annotated[str, A('command', help='The exact command string to revoke (as declared in config.yaml)')]



NODES = (
    C(('hooks',),
      help='Inspect and manage shell-script hooks',
      description='Inspect shell-script hooks declared in ~/.hermes/config.yaml, test them against synthetic payloads, and manage the first-use consent allowlist at ~/.hermes/shell-hooks-allowlist.json.',
      handler='hermes.cli.commands.hooks:usage', arguments=(S(dest='hooks_action'),)),
    C(('hooks', 'list'),
      aliases=('ls',), handler='hermes.cli.commands.hooks:listing',
      help='List configured hooks with matcher, timeout, and consent status'),
    C(('hooks', 'test'),
      help='Fire every hook matching <event> against a synthetic payload',
      handler='hermes.cli.commands.hooks:test', arguments=Test),
    C(('hooks', 'revoke'),
      aliases=('remove', 'rm'),
      help="Remove a command's allowlist entries (a running gateway drops it within about 30 seconds)",
      handler='hermes.cli.commands.hooks:revoke', arguments=Revoke),
    C(('hooks', 'doctor'), handler='hermes.cli.commands.hooks:doctor',
      help='Check each configured hook: exec bit, allowlist, mtime drift, JSON validity, and synthetic run timing'),
)

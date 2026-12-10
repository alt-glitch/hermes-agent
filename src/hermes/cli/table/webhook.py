"""`hermes webhook` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('webhook',),
      help='Manage dynamic webhook subscriptions',
      description='Create, list, and remove webhook subscriptions for event-driven agent activation',
      arguments=(
        S(dest='webhook_action'),
    )),
    C(('webhook', 'subscribe'),
      aliases=('add',),
      help='Create a webhook subscription',
      arguments=(
        A('name', help='Route name (used in URL: /webhooks/<name>)'),
        A('--prompt', default='', help='Prompt template with {dot.notation} payload refs'),
        A('--events', default='', help='Comma-separated event types to accept'),
        A('--description', default='', help='What this subscription does'),
        A('--skills', default='', help='Comma-separated skill names to load'),
        A('--deliver', default='log', help='Delivery target name: log, telegram, discord, slack, etc. Pass the chat ID with --deliver-chat-id.'),
        A('--deliver-chat-id', default='', help='Target chat ID for cross-platform delivery'),
        A('--secret', default='', help='HMAC secret (auto-generated if omitted)'),
        A('--signature', choices=('generic', 'github', 'gitlab', 'linear'), help='Signature scheme this route accepts; every other header family is rejected. generic (default for new routes) = X-Webhook-Signature-V2 + X-Webhook-Timestamp or Standard Webhooks/Svix; github = X-Hub-Signature-256; gitlab = X-Gitlab-Token or a GitLab signing token; linear = Linear-Signature. Kept on update when omitted.'),
        A('--route-profile', help="Bind the route to a multiplexed profile: only POSTs to /p/PROFILE/webhooks/<name> are accepted and the agent runs as that profile (default: default; kept on update). Changing an existing route's profile rotates its HMAC secret unless a different --secret is supplied. Distinct from the global -p/--profile, which picks the gateway whose subscriptions file is written.", metavar='PROFILE'),
        A('--deliver-only', action='store_true', help="Skip the agent — deliver the rendered prompt directly as the message. Zero LLM cost. Requires --deliver to be a real target (not 'log')."),
        A('--mirror-to-session', action='store_true', help="Also write each delivered message into the target chat's session, so replying to it in that chat has context. Only for sources whose content you trust in your conversation."),
        A('--script', default='', help='Filter/transform script under ~/.hermes/scripts/. The route payload is passed as JSON on stdin; empty stdout, [SILENT], or a nonzero exit code ignores the webhook.'),
        A('--cron-job', default='', help="Fire an existing cron job (by ID or name) when this route receives an event, instead of starting a fresh agent run. The rendered --prompt template is passed to the job as transient per-run context; the job's own prompt, skills, and delivery settings apply. Mutually exclusive with --deliver-only."),
    )),
    C(('webhook', 'list'),
      aliases=('ls',),
      help='List all dynamic subscriptions'),
    C(('webhook', 'remove'),
      aliases=('rm',),
      help='Remove a subscription',
      arguments=(
        A('name', help='Subscription name to remove'),
    )),
    C(('webhook', 'test'),
      help='Send a test POST to a webhook route',
      arguments=(
        A('name', help='Subscription name to test'),
        A('--payload', default='', help='JSON payload to send (default: test payload)'),
    )),
)

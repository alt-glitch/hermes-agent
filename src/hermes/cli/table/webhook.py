"""`hermes webhook`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class Subscribe(Args):
    name: Annotated[str, A('name', help='Route name (used in URL: /webhooks/<name>)')]
    prompt: Annotated[str, A('--prompt', default='', help='Prompt template with {dot.notation} payload refs')]
    events: Annotated[str, A('--events', default='', help='Comma-separated event types to accept')]
    description: Annotated[str, A('--description', default='', help='What this subscription does')]
    skills: Annotated[str, A('--skills', default='', help='Comma-separated skill names to load')]
    deliver: Annotated[str, A('--deliver', default='log', help='Delivery target name: log, telegram, discord, slack, etc. Pass the chat ID with --deliver-chat-id.')]
    deliver_chat_id: Annotated[str, A('--deliver-chat-id', default='', help='Target chat ID for cross-platform delivery')]
    secret: Annotated[str, A('--secret', default='', help='HMAC secret (auto-generated if omitted)')]
    signature: Annotated[str | None, A('--signature', choices=('generic', 'github', 'gitlab', 'linear'), help='Signature scheme this route accepts; every other header family is rejected. generic (default for new routes) = X-Webhook-Signature-V2 + X-Webhook-Timestamp or Standard Webhooks/Svix; github = X-Hub-Signature-256; gitlab = X-Gitlab-Token or a GitLab signing token; linear = Linear-Signature. Kept on update when omitted.')]
    route_profile: Annotated[str | None, A('--route-profile', help="Bind the route to a multiplexed profile: only POSTs to /p/PROFILE/webhooks/<name> are accepted and the agent runs as that profile (default: default; kept on update). Changing an existing route's profile rotates its HMAC secret unless a different --secret is supplied. Distinct from the global -p/--profile, which picks the gateway whose subscriptions file is written.", metavar='PROFILE')]
    deliver_only: Annotated[bool, A('--deliver-only', action='store_true', help="Skip the agent — deliver the rendered prompt directly as the message. Zero LLM cost. Requires --deliver to be a real target (not 'log').")]
    mirror_to_session: Annotated[bool, A('--mirror-to-session', action='store_true', help="Also write each delivered message into the target chat's session, so replying to it in that chat has context. Only for sources whose content you trust in your conversation.")]
    script: Annotated[str, A('--script', default='', help='Filter/transform script under ~/.hermes/scripts/. The route payload is passed as JSON on stdin; empty stdout, [SILENT], or a nonzero exit code ignores the webhook.')]
    cron_job: Annotated[str, A('--cron-job', default='', help="Fire an existing cron job (by ID or name) when this route receives an event, instead of starting a fresh agent run. The rendered --prompt template is passed to the job as transient per-run context; the job's own prompt, skills, and delivery settings apply. Mutually exclusive with --deliver-only.")]


class Remove(Args):
    name: Annotated[str, A('name', help='Subscription name to remove')]


class Probe(Args):
    name: Annotated[str, A('name', help='Subscription name to test')]
    payload: Annotated[str, A('--payload', default='', help='JSON payload to send (default: test payload)')]


NODES = (
    C(('webhook',),
      handler='hermes.cli.commands.webhook:usage',
      help='Manage dynamic webhook subscriptions',
      description='Create, list, and remove webhook subscriptions for event-driven agent activation',
      arguments=(
        S(dest='webhook_action'),
    )),
    C(('webhook', 'subscribe'),
      handler='hermes.cli.commands.webhook:subscribe_route',
      aliases=('add',),
      help='Create a webhook subscription',
      arguments=Subscribe),
    C(('webhook', 'list'),
      aliases=('ls',),
      help='List all dynamic subscriptions',
      handler='hermes.cli.commands.webhook:list_routes'),
    C(('webhook', 'remove'),
      handler='hermes.cli.commands.webhook:remove_route',
      aliases=('rm',),
      help='Remove a subscription',
      arguments=Remove),
    C(('webhook', 'test'),
      handler='hermes.cli.commands.webhook:test_route',
      help='Send a test POST to a webhook route',
      arguments=Probe),
)

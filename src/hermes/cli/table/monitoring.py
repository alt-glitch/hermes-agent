"""`hermes monitoring`: its command paths, in the order its help lists them."""

from hermes.cli.spec import C, S, handlers

_monitoring = handlers('hermes.cli.commands.monitoring')

NODES = (
    C(('monitoring',), handler=_monitoring('status'),
      help='Inspect gateway monitoring (health & diagnostics export)',
      description='Gateway monitoring: service health metrics plus redacted diagnostics, exported over OTLP to an operator-configured endpoint. Content-free by construction — no prompts, messages, tool args/results, or usage analytics. Configure under monitoring.* in config.yaml.',
      arguments=(
        S(dest='monitoring_action'),
    )),
    C(('monitoring', 'status'), handler=_monitoring('status'),
      help='Show monitoring settings, export state, and redaction posture'),
)

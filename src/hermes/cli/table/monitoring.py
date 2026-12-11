"""`hermes monitoring`: its command paths, in the order its help lists them."""

from hermes.cli.spec import C, S

NODES = (
    C(('monitoring',),
      help='Inspect gateway monitoring (health & diagnostics export)',
      description='Gateway monitoring: service health metrics plus redacted diagnostics, exported over OTLP to an operator-configured endpoint. Content-free by construction — no prompts, messages, tool args/results, or usage analytics. Configure under monitoring.* in config.yaml.',
      arguments=(
        S(dest='monitoring_action'),
    )),
    C(('monitoring', 'status'),
      help='Show monitoring settings, export state, and redaction posture'),
)

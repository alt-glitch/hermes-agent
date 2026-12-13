"""The egress credential firewall: iron-proxy between a sandbox and the internet.

A Docker sandbox holds only opaque proxy tokens; iron-proxy, a TLS-intercepting default-deny proxy running on
the host, swaps each token for the real credential on the way out to the provider's hosts, so a token that
leaks from the sandbox is useless anywhere else. Off unless `proxy.enabled` (set by `hermes egress setup`).

- ``providers``: which credentials can be swapped, on which hosts, and the token mappings.
- ``state``: `<home>/proxy/` (CA, proxy.yaml, mappings.json, management token, pidfile, log), written owner-only.
- ``daemon``: starting, stopping, reloading and probing the managed iron-proxy process.
- ``report``: the status as words (`hermes egress status`'s rows, `/status`'s egress section).
- ``sandbox``: what the Docker backend adds to a container (CA mount, proxy env, tokens) and the settings it
  refuses because they would bypass the proxy.
"""

__all__ = ["bitwarden", "daemon", "providers", "report", "sandbox", "state"]

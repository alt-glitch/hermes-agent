"""The gateway's HTTP API (`main`'s "API server" platform), by resource. The OpenAI-compatible routes still live
in `hermes.gateway._api` and move here route family by route family.

- `sessions`: `/api/sessions`: stored sessions as REST resources (list, create, read, rename and flag, delete,
  history pages, one message, fork, a turn answered whole or streamed, the model lock).
"""

from hermes.gateway.api.sessions import Sessions

__all__ = ["Sessions"]

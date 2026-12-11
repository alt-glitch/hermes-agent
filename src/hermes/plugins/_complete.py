"""`plugin.complete`: one call to a plugin's side-task model, resolved as Hermes resolves its own side tasks.

The route is `auxiliary.<task>` in the profile's config, else the main model's provider with its side-task
model (`hermes.model.auxiliary_request`), the same resolution the agent's title call uses. No tools, no
stream to show; `json=True` asks for a JSON object and parses it.
"""

from __future__ import annotations

import json as jsonlib
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from hermes_plugin import Completion, NoModel, PluginError

from hermes.core import units

if TYPE_CHECKING:
    from hermes.core.home import Home


class SideTasks:
    """The `Complete` collaborator of one profile: reads its config and credentials at each call."""

    def __init__(self, home: Home, environ: Mapping[str, str]) -> None:
        self.home, self.environ = home, environ

    def __call__(self, task: str, system: str, user: str, *, json: bool, max_tokens: int | None,
                 timeout: float | None) -> Completion:
        from hermes.core.config.env import EnvFile
        from hermes.core.config.store import ConfigStore
        from hermes.model import (
            AuthStore,
            ChatRequest,
            ModelError,
            RouteError,
            RouteRequest,
            auxiliary_request,
            resolve,
        )
        from hermes.model import complete as call_model

        try:
            dotenv = EnvFile.parse((self.home.path / ".env").read_bytes()).resolve(self.environ)
        except FileNotFoundError:
            dotenv = {}
        environ = {**self.environ, **dotenv}
        config = ConfigStore(self.home.path).load(lookup=environ.get)
        section = config.get("model")
        main = RouteRequest.from_section(section if isinstance(section, Mapping) else {})
        try:
            route = resolve(auxiliary_request(config.data, task, main), environ,
                            auth=AuthStore.at(self.home.path).read())
        except RouteError as error:
            raise NoModel(f"no model for the side task {task}: {error}") from None
        extra: dict[str, Any] = {"response_format": {"type": "json_object"}} if json else {}
        request = ChatRequest(({"role": "system", "content": system}, {"role": "user", "content": user}), (),
                              max_tokens=max_tokens, timeout=None if timeout is None else units.seconds(timeout),
                              extra_body=extra or None)
        try:
            reply = call_model(route, request, environ)
        except ModelError as error:
            raise PluginError(f"the {task} model failed: {error}") from None
        text = reply.text or ""
        return Completion(text=text, model=route.model, data=_object(text) if json else None)


def _object(text: str) -> Mapping[str, Any] | None:
    body = text.strip()
    if body.startswith("```"):
        body = body.strip("`").removeprefix("json").strip()
    try:
        value = jsonlib.loads(body)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None

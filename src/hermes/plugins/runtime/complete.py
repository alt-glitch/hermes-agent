"""`plugin.complete`: one call to a plugin's side-task model, resolved as Hermes resolves its own side tasks.

The route is `auxiliary.<task>` in the profile's config, else the main model's provider with its side-task
model (`hermes.model.auxiliary_request`), the same resolution the agent's title call uses. No tools, no
stream to show; `json=True` asks for a JSON object and parses it.
"""

import base64
import json as jsonlib
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from hermes_plugin import Completion, NoModel, PluginError

from hermes.core import units

if TYPE_CHECKING:
    from hermes.core.config.store import Config
    from hermes.core.home import Home


class SideTasks:
    """The `Complete` collaborator of one profile: reads its config and credentials at each call."""

    def __init__(self, home: Home, environ: Mapping[str, str]) -> None:
        self.home, self.environ = home, environ

    def __call__(self, task: str, system: str, user: str, *, json: bool, max_tokens: int | None,
                 timeout: float | None, temperature: float | None = None, images: Sequence[tuple[str, bytes]] = (),
                 inherit: str = "") -> Completion:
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
        timeout = _number(_tuning(config, task, inherit, "timeout"), timeout)
        temperature = _number(_tuning(config, task, inherit, "temperature"), temperature)
        content: str | list[dict[str, object]] = user
        if images:
            parts: list[dict[str, object]] = [{"type": "text", "text": user}]
            for mime, data in images:
                url = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
                parts.append({"type": "image_url", "image_url": {"url": url}})
            content = parts
        messages = ({"role": "system", "content": system},) if system else ()
        request = ChatRequest((*messages, {"role": "user", "content": content}), (),
                              max_tokens=max_tokens, timeout=None if timeout is None else units.seconds(timeout),
                              temperature=temperature, extra_body=extra or None)
        try:
            reply = call_model(route, request, environ)
        except ModelError as error:
            raise PluginError(f"the {task} model failed: {error}") from None
        text = reply.text or ""
        return Completion(text=text, model=route.model, data=_object(text) if json else None)


def _tuning(config: Config, task: str, inherit: str, key: str) -> object:
    """`auxiliary.<task>.<key>`, else (for a task declared with `inherit`) `auxiliary.<inherit>.<key>`, else None:
    `main`'s plugin tasks layered their own block over the inherited one key by key (inherit_from), and a value
    left empty meant "follow the base"."""
    for name in (task, inherit) if inherit else (task,):
        value = config.get(("auxiliary", name, key))
        if value is not None and value != "":
            return value
    return None


def _number(value: object, default: float | None) -> float | None:
    """A configured number (YAML may hold `45` or `"45"`), else *default*."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def _object(text: str) -> Mapping[str, Any] | None:
    body = text.strip()
    if body.startswith("```"):
        body = body.strip("`").removeprefix("json").strip()
    try:
        value = jsonlib.loads(body)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None

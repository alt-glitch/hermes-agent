"""Authority of the skills curator's standalone review, including the report-only preview."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType

from hermes.core.config.store import Config
from hermes.core.profiles.ownership import ProfileOwner
from hermes.model import Route, RouteRequest
from hermes.tools import ToolSurface


@dataclass(frozen=True, slots=True)
class CuratorTask:
    owner: ProfileOwner
    preview: bool

    def restrict(self, built: ToolSurface) -> ToolSurface:
        """Constrain dispatch, too. A provider can ask for a tool absent from its prompt."""
        allowed = {"skills_list", "skill_view"}
        if not self.preview:
            allowed.add("skill_manage")
        specs = {name: item for name, item in built.specs.items() if name in allowed}
        tools = tuple(tool for tool in built.reachable if tool["function"]["name"] in specs)
        return ToolSurface(tools=tools, reachable=tools, specs=MappingProxyType(specs),
                           toolsets=built.toolsets, registered=built.registered)

    @staticmethod
    def _slot(config: Config) -> Mapping[str, object]:
        # A half-configured slot inherits the whole next choice. Never combine
        # one endpoint's local key with another endpoint's URL.
        for key in (("auxiliary", "curator"), ("curator", "auxiliary")):
            values = config.get(key)
            if not isinstance(values, Mapping):
                continue
            provider = str(values.get("provider") or "").strip().lower()
            if provider not in ("", "auto") and str(values.get("model") or "").strip():
                return values
        return {}

    def request(self, config: Config, main: RouteRequest) -> RouteRequest:
        if slot := self._slot(config):
            return RouteRequest.from_section(slot, config.get("agent"), config=config.data)
        return main

    def overrides(self, config: Config, route: Route) -> Route:
        extra = self._slot(config).get("extra_body")
        if not isinstance(extra, Mapping) or not extra:
            return route
        return replace(route, quirks=replace(route.quirks, body={**route.quirks.body, **extra}))

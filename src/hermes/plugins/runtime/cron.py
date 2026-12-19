"""`plugin.cron` (API 1.6): one profile's scheduled jobs, as a plugin may touch them (`main`'s cron.plugin_api).

A plugin schedules a job of its own by name: the one named exactly that is returned as stored, and otherwise one is
created through the cronjob tool's own create path, so the job is the one `hermes cron add` would write (the
schedule parsed in the profile's time zone, the delivery checked, the run's toolsets kept). Nothing here runs a job.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime

from hermes_plugin import PluginError

from hermes.core.config.store import Config
from hermes.core.config.views import CronSection
from hermes.core.home import Home
from hermes.core.json import JsonObject
from hermes.tools.registry.types import ConversationState, ToolContext
from hermes.tools.scheduling.jobs import Store, StoreError
from hermes.tools.scheduling.tool.manage import cronjob_manage


class HostCron:
    def __init__(self, plugin: str, home: Home, environ: Mapping[str, str], config: Callable[[], Config]) -> None:
        self._plugin, self._home, self._environ, self._config = plugin, home, environ, config

    def ensure(self, name: str, *, prompt: str, schedule: str, repeat: int | None = None,
               deliver: str | None = None, toolsets: Sequence[str] = ()) -> str:
        if not isinstance(name, str) or not name or name != name.strip():
            raise PluginError(f"plugin {self._plugin}: a job name must not be empty or start or end with a space: "
                              f"{name!r}")
        try:
            named = [r for r in Store(self._home, datetime.now).read().records() if r.get("name") == name]
        except StoreError as error:
            raise PluginError(f"plugin {self._plugin}: the scheduled jobs cannot be read: {error}") from None
        if len(named) > 1:
            raise PluginError(f"plugin {self._plugin}: {len(named)} scheduled jobs are named {name!r}; nothing was "
                              "created")
        if named:
            return str(named[0]["id"])
        args: JsonObject = {"action": "create", "name": name, "prompt": prompt, "schedule": schedule,
                            "repeat": repeat, "deliver": deliver, "enabled_toolsets": [*toolsets] or None}
        # Created as `hermes cron add` creates one: by the profile's owner, outside any conversation.
        context = ToolContext(home=self._home, config=self._config(), environ=self._environ,
                              cwd=self._home.path, session_id="", platform="cli", state=ConversationState(),
                              async_delivery=False)
        result = json.loads(cronjob_manage(args, context))
        if not result.get("success"):
            raise PluginError(f"plugin {self._plugin}: the job {name!r} could not be scheduled: "
                              f"{result.get('error') or 'no reason given'}")
        return str(result["job_id"])

    def scheduling_allowed(self) -> bool:
        return self._config().view(CronSection).allow_agent_scheduling

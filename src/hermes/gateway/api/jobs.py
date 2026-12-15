"""The cron jobs API, `/api/jobs*`, as `main`'s API server answers it.

`main` (`gateway/platforms/api_server.py` `_handle_*_job` and `api_server_cron_jobs.py`, over `cron/jobs.py`):

- `GET /api/jobs` lists the enabled jobs (all with `include_disabled=true|1`), each as read (`view`) with its
  newest attempt and its live one (`latest_execution`, `live_execution`);
- `POST /api/jobs` checks name (required, at most 200 characters), schedule (required), prompt (at most 5000
  characters, the cron prompt scan) and repeat (a positive integer) in that order, then creates the job with the
  API as its origin and `deliver` local unless given;
- `GET`, `PATCH` (name, schedule, prompt, deliver, skills, skill, repeat, enabled, timezone only), `DELETE`,
  `POST .../pause`, `.../resume` and `.../run` (with an optional one-off `prompt`) on `/api/jobs/{id}`: an id that
  is not 12 hex characters is a 400, an unknown one a 404 `Job not found`; a refused value is a 400 with the
  store's words.

Every change goes through the cron tool (`cronjob_manage`), the one writer `hermes cron` and the agent share (a
created job's origin is then set to the API's under the same file lock); the answer is the stored record read back.
Answers are `(status, body)`: the API module writes them.
"""

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.config.store import ConfigStore
from hermes.core.json import JsonObject, JsonValue
from hermes.gateway.listener.server import Request
from hermes.tools.registry.types import ConversationState, ToolContext
from hermes.tools.scheduling import jobs as store
from hermes.tools.scheduling.tool import executions, scan
from hermes.tools.scheduling.tool.context import Call
from hermes.tools.scheduling.tool.manage import OperatorOptions, cronjob_manage

if TYPE_CHECKING:
    from hermes.gateway.process.runtime import Runtime

type Answer = tuple[int, JsonValue]

_ID = re.compile(r"[a-f0-9]{12}")
_UPDATABLE = ("name", "schedule", "prompt", "deliver", "skills", "skill", "repeat", "enabled", "timezone")
MAX_NAME, MAX_PROMPT = 200, 5000
NOT_FOUND: Answer = (404, {"error": "Job not found"})


def _error(status: int, message: str) -> Answer:
    return status, {"error": message}


def _prompt_refusal(prompt: str) -> Answer | None:
    if len(prompt) > MAX_PROMPT:
        return _error(400, f"Prompt must be ≤ {MAX_PROMPT} characters")
    if prompt and (blocked := scan.scan_prompt(prompt)):
        return _error(400, blocked)
    return None


def _clean(value: str, limit: int = 200) -> str:
    return value.replace("\r", " ").replace("\n", " ").strip()[:limit]


def origin(request: Request) -> JsonObject:
    """`main`'s `_cron_origin_from_request`: the API as the chat, with the request's source facts."""
    found: JsonObject = {"platform": "api_server", "chat_id": "api"}
    facts = (("source_ip", _clean(request.peer)), ("peer_ip", _clean(request.peer)),
             ("forwarded_for", _clean(request.headers.get("x-forwarded-for", ""))),
             ("real_ip", _clean(request.headers.get("x-real-ip", ""))),
             ("user_agent", _clean(request.headers.get("user-agent", ""), 300)),
             ("peer_principal", _clean(request.headers.get("x-hermes-peer-principal", ""), 128)))
    found.update({key: value for key, value in facts if value})
    return found


class Jobs:
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime

    def _context(self) -> ToolContext:
        home = self.runtime.home
        config = ConfigStore(home.path).load(lookup=self.runtime.environ.get)
        return ToolContext(home=home, cwd=Path(self.runtime.cwd or home.path), environ=self.runtime.environ,
                           config=config, session_id="api_server", platform="api_server",
                           state=ConversationState(), async_delivery=False)

    def _store(self) -> store.Store:
        """The jobs file, its clock in the profile's zone (as the tool writes it)."""
        return Call.of({}, self._context()).store

    def _manage(self, args: Mapping[str, Any], editor: OperatorOptions | None = None) -> JsonObject:
        return json.loads(cronjob_manage(dict(args), self._context(), editor=editor))

    def _record(self, job_id: str) -> JsonObject | None:
        found = self._store().read().find(job_id)
        return store.view(found) if found is not None else None

    def handle(self, request: Request, path: str) -> Answer | None:
        """The answer for a `/api/jobs*` request; None for a path or method this API does not serve."""
        parts = path.strip("/").split("/")
        match request.method, parts[2:]:
            case "GET", []:
                return self.listed(request.query.get("include_disabled", "").lower() in ("true", "1"))
            case "POST", []:
                return self.create(request)
            case _, [job_id, *rest] if not _ID.fullmatch(job_id):
                return _error(400, "Invalid job ID format") if self._served(request.method, rest) else None
            case "GET", [job_id]:
                found = self._record(job_id)
                return (200, {"job": found}) if found is not None else NOT_FOUND
            case "PATCH", [job_id]:
                return self.update(job_id, request)
            case "DELETE", [job_id]:
                return self.delete(job_id)
            case "POST", [job_id, "pause" | "resume" as verb]:
                return self._act(job_id, {"action": verb})
            case "POST", [job_id, "run"]:
                return self.run(job_id, request)
            case _:
                return None

    @staticmethod
    def _served(method: str, rest: list[str]) -> bool:
        return (method in ("GET", "PATCH", "DELETE") and not rest) or (
            method == "POST" and rest in (["pause"], ["resume"], ["run"]))

    def listed(self, include_disabled: bool) -> Answer:
        records = [store.view(r) for r in self._store().read().records()]
        if not include_disabled:
            records = [r for r in records if r.get("enabled", True)]
        latest, live = executions.newest(self._store().cron_dir, [str(r["id"]) for r in records])
        for record in records:
            record["latest_execution"] = latest.get(str(record["id"]))
            record["live_execution"] = live.get(str(record["id"]))
        return 200, {"jobs": [*records]}

    def create(self, request: Request) -> Answer:
        try:
            body = request.json()
        except ValueError as error:
            return _error(400, str(error))
        if not isinstance(body, dict):
            return _error(400, "Request body must be a JSON object")
        name, schedule = str(body.get("name") or "").strip(), str(body.get("schedule") or "").strip()
        prompt, repeat = body.get("prompt", ""), body.get("repeat")
        if not name:
            return _error(400, "Name is required")
        if len(name) > MAX_NAME:
            return _error(400, f"Name must be ≤ {MAX_NAME} characters")
        if not schedule:
            return _error(400, "Schedule is required")
        if refusal := _prompt_refusal(str(prompt or "")):
            return refusal
        if repeat is not None and (not isinstance(repeat, int) or repeat < 1):
            return _error(400, "Repeat must be a positive integer")
        args: JsonObject = {"action": "create", "prompt": prompt, "schedule": schedule, "name": name,
                            "deliver": body.get("deliver", "local")}
        args.update({key: body[key] for key in ("paused", "paused_reason", "timezone") if key in body})
        if body.get("skills"):
            args["skills"] = body["skills"]
        if repeat is not None:
            args["repeat"] = repeat
        made = self._manage(args)
        if not made.get("success"):
            return _error(400, str(made.get("error")))
        with self._store().editing() as jobs:   # the API is where it came from (no chat made it)
            found = jobs.find(str(made["job_id"]))
            if found is not None:
                found["origin"] = origin(request)
                jobs.put(found)
        return (200, {"job": found}) if found is not None else NOT_FOUND

    def update(self, job_id: str, request: Request) -> Answer:
        try:
            body = request.json()
        except ValueError as error:
            return _error(400, str(error))
        if not isinstance(body, dict):
            return _error(400, "Request body must be a JSON object")
        changes = {key: body[key] for key in _UPDATABLE if key in body}
        if not changes:
            return _error(400, "No valid fields to update")
        for key in ("name", "prompt", "schedule"):
            if key in changes and not isinstance(changes[key], str):
                return _error(400, f"{key.capitalize()} must be a string")
        if "name" in changes and len(changes["name"]) > MAX_NAME:
            return _error(400, f"Name must be ≤ {MAX_NAME} characters")
        if "prompt" in changes and (refusal := _prompt_refusal(changes["prompt"])):
            return refusal
        enabled = changes.pop("enabled", None)
        editor = OperatorOptions(enabled=bool(enabled)) if enabled is not None else None
        return self._act(job_id, {"action": "update", **changes}, editor)

    def delete(self, job_id: str) -> Answer:
        if self._record(job_id) is None:
            return NOT_FOUND
        done = self._manage({"action": "remove", "job_id": job_id})
        return (200, {"ok": True}) if done.get("success") else NOT_FOUND

    def run(self, job_id: str, request: Request) -> Answer:
        try:
            body = request.json()
        except ValueError:
            body = None
        extra = body.get("prompt") if isinstance(body, dict) else None
        if extra is not None and (refusal := _prompt_refusal(str(extra))):
            return refusal
        # `main`'s run now also resumes a paused job (`trigger_job`): the operator asked for it.
        return self._act(job_id, {"action": "run", "prompt": str(extra) if extra else None},
                         OperatorOptions(resume=True))

    def _act(self, job_id: str, args: JsonObject, editor: OperatorOptions | None = None) -> Answer:
        if self._record(job_id) is None:
            return NOT_FOUND
        done = self._manage({**args, "job_id": job_id}, editor)
        if not done.get("success"):
            return _error(400, str(done.get("error")))
        found = self._record(job_id)
        return (200, {"job": found}) if found is not None else NOT_FOUND

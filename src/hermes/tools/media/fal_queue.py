"""Queue transport for FAL image and video generation. A selected credential stays on its origin."""

import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.core.endpoint import Endpoint
from hermes.core.json import JsonObject, as_str, parse_object
from hermes.core.scalars import parse_bool, parse_float
from hermes.core.secret import Secret
from hermes.core.units import seconds
from hermes.tools.net import Endpoints, Http, HttpError
from hermes.tools.registry.types import ToolContext
from hermes.tools.specs import availability
from hermes.tools.web.settings import WebSettings, selection_error


def stored_selection(ctx: ToolContext, section: str) -> str | None:
    raw = ctx.config.user.get(section)
    if not isinstance(raw, Mapping):
        return None
    if parse_bool(raw.get("use_gateway")):
        return "nous"
    return next((str(raw[k]).strip().lower() for k in ("provider", "backend", "cloud_provider")
                 if raw.get(k) is not None and str(raw[k]).strip()), None)


class Interrupted(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Result:
    request_id: str
    body: JsonObject


@dataclass(frozen=True, slots=True)
class Queue:
    origin: str
    key: Secret
    http: Http
    managed: bool
    media: str

    def _submit(self, app: str, payload: Mapping[str, Any], auth: dict[str, str]) -> JsonObject:
        url = f"{self.origin.rstrip('/')}/{app}"
        attempt = 0
        while True:
            self.http.cancel.check()
            headers = {**auth, "x-idempotency-key": str(uuid.uuid4())}
            res = self.http.post(url, json_body=dict(payload), headers=headers, redirects=0, raise_for_status=False)
            if res.status == 429 and self.managed:
                delay = parse_float(res.headers.get("retry-after"), -1)
                if attempt or not 0 <= delay <= 30:
                    raise ValueError(f"Nous gateway rate limited FAL {self.media.lower()} generation. Retry later.")
                attempt += 1
                self.http.cancel.wait(seconds(delay))
                continue
            if not 200 <= res.status < 300:
                raise HttpError(res.status, "FAL submission failed", res.body, url)
            return parse_object(res.body)

    def _url(self, value: object) -> str:
        if not isinstance(value, str) or Endpoint.parse(value).origin != Endpoint.parse(self.origin).origin:
            raise ValueError("FAL returned a queue URL outside the configured origin")
        return value

    def run(self, app: str, payload: Mapping[str, Any]) -> Result:
        auth = {"Authorization": f"Key {self.key.reveal()}"}
        handle = self._submit(app, payload, auth)
        status = self._url(handle.get("status_url"))
        result = self._url(handle.get("response_url"))
        deadline = time.monotonic() + 900
        while True:
            if self.http.cancel.is_set:
                raise Interrupted(f"{self.media} generation interrupted by user — abandoned the in-flight FAL job.")
            if time.monotonic() >= deadline:
                raise TimeoutError("FAL job did not finish within 900s")
            res = self.http.get(status, params={"logs": "false"}, headers=auth, redirects=0)
            state = parse_object(res.body).get("status")
            if state == "COMPLETED":
                break
            if state not in ("IN_QUEUE", "IN_PROGRESS"):
                raise ValueError(f"FAL job ended with status {state!r}")
            self.http.cancel.wait(seconds(2))
        # The SDK finishes its event loop then asks for final status before fetching the response.
        self.http.get(status, params={"logs": "false"}, headers=auth, redirects=0)
        body = parse_object(self.http.get(result, headers=auth, timeout=120.0, redirects=0).body)
        return Result(as_str(handle.get("request_id")) or "", body)


def queue(ctx: ToolContext, endpoints: Endpoints, section: str, no_backend: str) -> Queue:
    selected = stored_selection(ctx, section)
    http = Http(ctx.environ, cancel=ctx.cancel, timeout=60.0)
    media = "Video" if section == "video_gen" else "Image"
    key = availability.env(ctx, "FAL_KEY")
    if selected != "nous" and key:
        domain = availability.env(ctx, "FAL_RUN_HOST") or "fal.run"
        host = availability.env(ctx, "FAL_QUEUE_RUN_HOST") or f"queue.{domain}"
        return Queue(endpoints.url(f"https://{host}"), Secret(key), http, False, media)
    if selected not in (None, "nous"):
        raise ValueError(selection_error(selected, "FAL_KEY is not set", section))
    settings = WebSettings.read(ctx)
    if token := settings.entitled_gateway_token():
        return Queue(endpoints.url(settings.gateway_url("fal-queue")), Secret(token), http, True, media)
    if selected:
        raise ValueError(selection_error(selected, "the Nous Tool Gateway is not available "
                                         "(not entitled or unreachable)", section))
    raise ValueError(no_backend)

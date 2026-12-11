"""microsoft-teams-apps (2.1.1), the Bot Framework SDK, set up as `main`'s adapter sets it up.

The SDK verifies each webhook's bearer token (its `InboundActivityTokenValidator`: Bot Framework keys, or
the sending tenant's Azure AD keys for Agent 365, through PyJWT's `PyJWKClient`), turns the activity into
its typed models and calls our handlers, gets the bot's token with msal and writes to the connector over
httpx. What `main` adds around it, kept here:

- the import: `microsoft_teams.apps.app` calls `load_dotenv(find_dotenv(usecwd=True))` when imported,
  which would pour a `.env` found from the gateway's working directory into `os.environ` (`main` #62935),
  so `load_dotenv` is a no-op for the import;
- `Bridge`, the SDK's `HttpServerAdapter`: the SDK hands it the messaging route and the gateway's own
  listener serves it (the SDK's default would be FastAPI under uvicorn);
- `precheck`: a token that cannot be one of ours (not RS256, no key id, another audience, an issuer that
  is neither the Bot Framework nor an Azure AD tenant) is refused before the SDK looks up keys for it;
- `Guard`: the SDK's key lookup is synchronous inside its async validator, so validation runs in a
  worker thread, one at a time; and a key id the cached set lacks refetches the set at most three times in
  ten seconds, past that the webhook answers 503 with the wait, so forged key ids cannot make us hammer
  Microsoft.
"""

import asyncio
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, cast

import dotenv
import jwt


def _no_dotenv(*_args: Any, **_kwargs: Any) -> bool:
    return False


_load_dotenv = dotenv.load_dotenv
dotenv.load_dotenv = cast("Any", _no_dotenv)
try:
    from microsoft_teams.api import (
        Attachment,
        ClientCredentials,
        InvokeResponse,
        MessageActivity,
        MessageActivityInput,
        SentActivity,
        TypingActivityInput,
    )
    from microsoft_teams.api.activities.invoke.adaptive_card import AdaptiveCardInvokeActivity
    from microsoft_teams.api.auth.cloud_environment import PUBLIC, CloudEnvironment, with_overrides
    from microsoft_teams.api.models.adaptive_card import AdaptiveCardActionCardResponse
    from microsoft_teams.apps import ActivityContext, App
    from microsoft_teams.apps.auth.token_validator import TokenValidator
    from microsoft_teams.apps.http.adapter import HttpMethod, HttpRequest, HttpResponse, HttpRouteHandler
    from microsoft_teams.cards import AdaptiveCard, ExecuteAction, TextBlock
    from microsoft_teams.common import ClientOptions
finally:
    dotenv.load_dotenv = _load_dotenv

__all__ = ["PUBLIC", "ActivityContext", "AdaptiveCard", "AdaptiveCardActionCardResponse", "AdaptiveCardInvokeActivity",
           "Admission", "App", "Attachment", "Bridge", "ClientCredentials", "ClientOptions", "CloudEnvironment",
           "ExecuteAction", "Guard", "InvokeResponse", "MessageActivity", "MessageActivityInput", "SentActivity",
           "TextBlock", "TypingActivityInput", "admission", "precheck", "with_overrides"]

PATH = "/api/messages"
_TENANT = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_FETCHES, _WINDOW = 3, 10.0


@dataclass
class Admission:
    """One webhook request on its way through the SDK: the activity as posted, and what the token check
    said (the key-fetch wait when the budget was spent, the reason when it refused)."""

    activity: Mapping[str, Any]
    wait: int = 0
    refused: str | None = None


admission: ContextVar[Admission | None] = ContextVar("teams_admission", default=None)


class Bridge:
    """The SDK's `HttpServerAdapter`: it registers the messaging route here, the gateway's listener serves it."""

    def __init__(self) -> None:
        self.route: HttpRouteHandler | None = None

    def register_route(self, method: HttpMethod, path: str, handler: HttpRouteHandler) -> None:
        if method == "POST" and path == PATH:
            self.route = handler

    def serve_static(self, path: str, directory: str) -> None:
        return None

    async def start(self, port: int) -> None:
        raise NotImplementedError("the gateway's listener serves the Teams webhook")

    async def stop(self) -> None:
        return None

    async def handle(self, activity: Mapping[str, Any], authorization: str) -> HttpResponse:
        if self.route is None:
            raise RuntimeError("the Teams app is not initialized")
        return await self.route(HttpRequest(body=dict(activity), headers={"authorization": authorization}))


def precheck(authorization: str, app_id: str, cloud: CloudEnvironment) -> str | None:
    """Why *authorization* cannot be a token for this bot, read without its signature (`main`'s precheck),
    or None. The SDK still verifies the signature and every claim before an activity is read."""
    if not authorization.startswith("Bearer "):
        return "missing or malformed Authorization header"
    token = authorization.removeprefix("Bearer ")
    try:
        header = jwt.get_unverified_header(token)
        claims = jwt.decode(token, algorithms=["RS256"], options={"verify_signature": False})
    except jwt.PyJWTError as error:
        return f"unreadable token: {error}"
    kid = header.get("kid")
    if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
        return "unexpected token algorithm or key id"
    audience = claims.get("aud")
    if not any(a in (app_id, f"api://{app_id}", f"api://botid-{app_id}")
               for a in (audience if isinstance(audience, list) else [audience])):
        return "unexpected token audience"
    issuer, tenant = claims.get("iss"), claims.get("tid")
    if issuer != cloud.token_issuer and not (
            isinstance(tenant, str) and _TENANT.fullmatch(tenant)
            and issuer in (f"{cloud.login_endpoint}/{tenant}/v2.0", f"https://sts.windows.net/{tenant}/")):
        return "unexpected token issuer or tenant"
    return None


class Guard:
    """The SDK's token check moved to a worker thread, its signing-key fetches under a budget."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._fetches: deque[float] = deque()
        self._lock = threading.Lock()

    def install(self, app: App) -> None:
        validator = app.server._token_validator   # set by `App.initialize`; None only when auth is opted out
        if validator is None:
            raise RuntimeError("the Teams SDK did not set up its token validator")
        validate = validator.validate_token
        budgeted: set[int] = set()
        worker_lock = asyncio.Lock()

        def budget(target: TokenValidator, *, reserved: bool = False) -> TokenValidator:
            client = target._jwks_client
            if id(client) not in budgeted:
                fetch = client.fetch_data

                def fetch_within_budget() -> Any:
                    nonlocal reserved
                    if not reserved and not self._spend():
                        raise jwt.PyJWKClientError("Teams signing-key refresh budget spent")
                    reserved = False
                    return fetch()

                client.fetch_data = fetch_within_budget
                budgeted.add(id(client))
            return target

        entra = validator._get_entra_validator

        def entra_within_budget(tenant_id: str) -> TokenValidator:
            cold = tenant_id not in validator._entra_validators_by_tenant   # a new key client always fetches
            if cold and not self._spend():
                raise jwt.PyJWKClientError("Teams signing-key refresh budget spent")
            return budget(entra(tenant_id), reserved=cold)

        budget(validator._service_validator)
        validator._get_entra_validator = entra_within_budget

        def finished(task: asyncio.Task[Any]) -> None:
            worker_lock.release()
            if not task.cancelled():
                task.exception()

        async def validate_in_worker(raw_token: str, service_url: str | None = None) -> dict[str, Any]:
            await worker_lock.acquire()   # the SDK's key caches are not shared across threads safely
            worker = asyncio.create_task(asyncio.to_thread(lambda: asyncio.run(validate(raw_token, service_url))))
            worker.add_done_callback(finished)
            try:
                return await asyncio.shield(worker)
            except Exception as error:
                if (current := admission.get()) is not None:
                    current.refused = str(error) or type(error).__name__
                raise

        validator.validate_token = validate_in_worker

    def _spend(self) -> bool:
        """Whether a key fetch may go now; when not, the wait is left on the request's admission."""
        with self._lock:
            now = self.clock()
            while self._fetches and now - self._fetches[0] >= _WINDOW:
                self._fetches.popleft()
            if len(self._fetches) < _FETCHES:
                self._fetches.append(now)
                return True
            wait = max(1, int(_WINDOW - (now - self._fetches[0]) + 0.999))
        if (current := admission.get()) is not None:
            current.wait = wait
        return False

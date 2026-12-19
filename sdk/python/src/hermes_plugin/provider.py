"""A model provider whose transport is the plugin's own code (API 1.1).

A `[[provider]]` with `transport = "module:function"` is called once per model request:

    def stream(call: ProviderCall) -> Iterable[dict]:
        ...yield OpenAI `chat.completion.chunk` dicts...

Hermes folds the chunks into the reply exactly as it folds a chat-completions stream from any HTTP
provider (text, `reasoning_content`, `tool_calls` by index, `reasoning_details`, `finish_reason`,
`usage`), so recovery, fallback and the transcript need nothing special. The last chunk carries
`finish_reason`; one carrying `usage` lets Hermes count tokens.

A failure the plugin understands is raised as `ProviderError` with one of `REASONS`, so Hermes' recovery
(wait and retry, fall back to the next provider, ask the user to sign in) does the right thing; any other
exception is an `unknown` failure carrying its words.

Sign-in: `sign_in = "module:function"` runs when the user signs in (`hermes auth add <provider>`):

    def sign_in(ui: SignIn) -> Credential

and `refresh = "module:function"` when the stored credential is near its `expires_at`:

    def refresh(credential: Credential, plugin: Plugin) -> Credential

(1.6) `status = "module:function"` words `hermes auth status <provider>` and the desktop's account card, and
`sign_out = "module:function"` runs `hermes auth logout|disconnect <provider>` (a provider whose sign-in keeps
state of its own beside the credential, such as a device key, removes it there):

    def status(credentials: Sequence[Credential], plugin: Plugin) -> ProviderStatus
    def sign_out(credentials: Sequence[Credential], plugin: Plugin, *, revoke: bool, account: str) -> SignedOut

(1.6) A provider keyed by API key variables (`keys = [...]`) gets the key Hermes picked as `call.credential` (kind
`api_key`), and may check a key the person gives `hermes setup` / `hermes model` before it is chosen
(`check_key = "module:function"`, a refusal stops the choice):

    def check_key(key: str, plugin: Plugin) -> KeyCheck

Hermes keeps the credential (in the profile's `auth.json`, beside every other provider's sign-in),
refreshes it once even when several processes need it, and hands the current one to the transport as
`call.credential`. A plugin never reads or writes `auth.json` itself.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from hermes_plugin.ids import Seconds, seconds

if TYPE_CHECKING:
    from hermes_plugin._internal.context import Plugin

REASONS = ("auth", "auth_permanent", "billing", "rate_limit", "overloaded", "server_error", "timeout",
           "context_overflow", "payload_too_large", "model_not_found", "format_error", "content_filter",
           "unknown")
"""Why a request failed, in Hermes' own words for it (its recovery acts on these)."""

SIGN_IN_TIMEOUT = seconds(600.0)
"""How long `SignIn.redirect` waits for the browser by default (`main`'s plugin PKCE login: 10 minutes)."""


class ProviderError(Exception):
    """A model request failed for a reason the plugin knows.

    `reason` is one of `REASONS`; `retryable` False stops Hermes retrying the same provider; `fallback`
    False keeps Hermes from moving to the user's next provider (for a plan limit the next one may bill);
    `status` is the upstream HTTP status when there was one; `retry_after` seconds when the upstream said.
    (1.6) `as_is` True: `message` is already a whole account for a person (the upstream's status, its words and
    the fix), so Hermes shows it after "Provider said:" as written (up to 1,000 characters) instead of
    "HTTP <status>: " and its first 300."""

    def __init__(self, message: str, *, reason: str = "unknown", retryable: bool | None = None,
                 fallback: bool | None = None, status: int | None = None,
                 retry_after: float | None = None, as_is: bool = False) -> None:
        super().__init__(message)
        self.reason = reason if reason in REASONS else "unknown"
        self.retryable = retryable
        self.fallback = fallback
        self.status = status
        self.retry_after = retry_after
        self.as_is = as_is


@dataclass(frozen=True, slots=True)
class Reasoning:
    """How much the model should think: `enabled` False is "off"; `effort` is the level the user chose
    (`minimal`, `low`, `medium`, `high`, `xhigh`, `max`) or "" for the provider's default."""

    enabled: bool = True
    effort: str = ""


@dataclass(frozen=True, slots=True)
class Credential:
    """A stored sign-in. `kind` is the plugin's own word for it (`oauth`, `token`, `directory`, ...);
    `secret` is what the transport needs (a token, a path); `expires_at` is epoch seconds or None (never
    refreshed); `extra` holds anything else the plugin keeps with it (JSON values)."""

    kind: str
    secret: str
    label: str = ""
    expires_at: float | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)
    id: str = ""
    """(1.6) The stored row's id when Hermes hands a stored credential over ("" for a new one)."""


@dataclass(frozen=True, slots=True)
class ProviderStatus:
    """(1.6) What `hermes auth status <provider>` prints (`lines`, as they are) and the desktop's account card
    shows (`logged_in`, `label`: the account's name or email)."""

    logged_in: bool
    label: str = ""
    lines: Sequence[str] = ()


@dataclass(frozen=True, slots=True)
class SignedOut:
    """(1.6) The answer of `sign_out`: the ids of the stored credentials Hermes removes (`Credential.id`) and the
    words the person reads."""

    removed: Sequence[str] = ()
    message: str = ""


@dataclass(frozen=True, slots=True)
class KeyCheck:
    """(1.6) The answer of `check_key`: `ok` False keeps `hermes setup` / `hermes model` from choosing the provider
    with this key; `lines` are printed as they are, either way."""

    ok: bool
    lines: Sequence[str] = ()


class SignIn(Protocol):
    """What a sign-in flow can do with the person signing in (a terminal or the desktop app). (1.6) `plugin` is the
    plugin's handle for the profile signing in (its `home`, `secret(...)`, ...)."""

    @property
    def plugin(self) -> Plugin: ...

    def show(self, text: str) -> None:
        """Show a line (a code to type, a status)."""
        ...

    def open(self, url: str, code: str = "") -> None:
        """Open *url* in a browser when one is available, else show it; *code* is a device code the person
        types there (RFC 8628), shown beside the address (the desktop app shows both on its screen)."""
        ...

    def ask(self, prompt: str, *, secret: bool = False) -> str:
        """Ask for one line; *secret* hides what is typed. Raises KeyboardInterrupt when the person cancels."""
        ...

    def redirect(self, authorize: Callable[[str], str], *, callback: str = "/callback", port: int = 0,
                 timeout: Seconds = SIGN_IN_TIMEOUT, label: str = "") -> Mapping[str, str]:
        """(1.6) A browser sign-in that comes back to this machine (OAuth's loopback redirect, RFC 8252).

        Hermes listens on `http://127.0.0.1:<port><callback>` (*port* 0: a free one), calls `authorize(redirect_uri)`
        for the address to open, opens or shows it, and returns the query the browser came back with (`code`,
        `state`, `error`, `error_description`, whichever were sent). On a terminal the person may instead paste
        the address the browser ended on (a Hermes reached over SSH), read the same way. *label* names what the
        person authorizes ("Open this URL to authorize Hermes with <label>"). Comparing `state` is the plugin's.
        Raises TimeoutError after *timeout* seconds, KeyboardInterrupt when the person cancels."""
        ...


@dataclass(frozen=True, slots=True)
class ProviderCall:
    """One model request for a plugin transport.

    `messages` and `tools` are in the OpenAI chat-completions shape Hermes keeps its transcript in
    (assistant rows carry the `reasoning_details` an earlier reply of this provider streamed, so the
    transport can replay its own opaque state). `model` is the id after the provider's `aliases`.
    `purpose` is `main` or `auxiliary` (a side task: titles, summaries; `task` names it).
    `environ` is the environment for a program the transport starts: Hermes' child allowlist over the
    profile's environment, plus the names the provider declares in `env`. `cancelled()` turns true when
    the user interrupts: stop the work and return. `timeout` is the read timeout in seconds. (1.6) `base_url` is
    the endpoint a provider that declares one (`[[provider]] base_url`) is to reach: `model.base_url` when the
    user set it for this provider, else its `base_url_env` variable, else the declared one ("" when it declares
    none); keys Hermes stored for that endpoint are the ones it hands over."""

    provider: str
    model: str
    messages: Sequence[Mapping[str, Any]]
    tools: Sequence[Mapping[str, Any]]
    plugin: Plugin
    session_id: str = ""
    purpose: str = "main"
    task: str = ""
    max_tokens: int | None = None
    temperature: float | None = None
    reasoning: Reasoning | None = None
    response_format: Mapping[str, Any] | None = None
    cache_ttl: str = "5m"
    timeout: float = 180.0
    credential: Credential | None = None
    environ: Mapping[str, str] = field(default_factory=dict)
    cancelled: Callable[[], bool] = lambda: False
    base_url: str = ""

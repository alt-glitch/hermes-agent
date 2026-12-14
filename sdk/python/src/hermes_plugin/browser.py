"""(API 1.6) A browser that holds its own pages, so `browser_vault` can fill the page the agent drives there.

Hermes' own browser tools reach their pages over CDP. A plugin browser with another transport (Camofox's REST
server, say) declares one `browser_page` backend; while it holds a live page for a conversation, `browser_vault`
runs its inspection, origin check and fill scripts on that page instead of over CDP::

    [[backend]]
    family = "browser_page"
    name = "camofox"
    label = "Camofox"
    factory = "vault:pages"

`factory(plugin)` returns a `PageBackend`. No config key picks it: the backend that answers `has_page` for the
conversation is used, and a fill stays on the page whose origin it checked (a page that comes or goes in between
refuses the fill). Hermes keeps the secret contract: it wraps every script that carries a credential so a page
exception never reaches the backend's error text, replaces every failure on that path with fixed words, and adds
the filled value to the conversation's redaction set (what `ToolCall.redact` masks).
"""

from typing import NewType

from hermes_plugin._internal.context import JsonValue

PageSessionId = NewType("PageSessionId", str)
"""An opaque conversation id from Hermes: the `session_id` of the plugin's own tool calls in that conversation."""


class PageBackend:
    """A plugin browser's pages, as `browser_vault` reaches them. Hermes calls both methods through its call
    boundary (a deadline, every exception caught), so a slow or failing backend refuses the fill, nothing more."""

    def has_page(self, session_id: PageSessionId) -> bool:
        """True when this backend already holds a live page for the conversation *session_id* (the agent opened it
        with the plugin's tools). Cheap and without side effects: never open a tab or a session to answer."""
        return False

    def evaluate(self, session_id: PageSessionId, expression: str, *, secret: bool) -> JsonValue:
        """Evaluate the JavaScript *expression* on the conversation's current page and return its value (plain
        JSON data); raise on failure. Never open a tab.

        With *secret* the expression carries a credential: send it only over a transport that keeps it out of argv
        and off the network in clear text (loopback or HTTPS), never follow a redirect with it, and never log it.
        Return the expression's own value without resolving it as a promise: every vault script answers
        synchronously, and awaiting a value would let the page answer through `Object.prototype.then`."""
        raise NotImplementedError

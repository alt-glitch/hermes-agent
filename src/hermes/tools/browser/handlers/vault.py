"""browser_vault: fill saved logins, one-time codes, cards and addresses into the current browser page
without any secret entering the conversation.

Backends: the local vault (`vault.store`). 1Password and Bitwarden logins are not in this build, so
`unlock` names no backend and `list` shows only the local vault. A secret is registered with the
conversation's redaction set before it touches the page, so a later browser result that echoes it is
masked. Every write is bound to the item's saved origin, checked before the secret is resolved and
again inside the page right before the write.
"""

import json
import re
import time
from typing import Any

from hermes.core.config.views import VaultSection
from hermes.core.redact import OneTimeCode
from hermes.tools.browser import session
from hermes.tools.browser.session import BrowserState, Kind
from hermes.tools.browser.vault import page as _vault_page
from hermes.tools.browser.vault.page import Page, PageError
from hermes.tools.browser.vault.store import Item, VaultError, VaultStore, totp
from hermes.tools.questions.types import Approval, ApprovalReply, NoReply, Secret, SecretReply
from hermes.tools.registry.types import ToolContext

_PHONE = re.compile(r"(?:\(\s*)?\+?[\d\s().-]+")


def _dump(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _fail(error: str, kind: str | None = None, **extra: Any) -> dict[str, Any]:
    return {"success": False, **({"error_type": kind} if kind else {}), "error": error, **extra}


def _store(ctx: ToolContext) -> VaultStore:
    return VaultStore(ctx.home.path, storage=ctx.config.view(VaultSection).key_storage)


def _list(ctx: ToolContext) -> dict[str, Any]:
    items, errors = [], []
    try:
        found = _store(ctx).items()
    except VaultError as exc:
        found, errors = [], [{"backend": "local", "error": str(exc)[:200]}]
    for item in found:
        entry: dict[str, Any] = {"handle": item.id, "backend": "local", "label": item.label, "kind": item.kind,
                                 "origin": item.origin, "available": item.kind == "login" or bool(item.origin)}
        if item.has_otp:
            entry["two_factor"] = "automatic"
        if item.identifier:
            entry["identifier"], entry["identifier_type"] = item.identifier.value, item.identifier.kind
        items.append(entry)
    out: dict[str, Any] = {"success": True, "items": items}
    if not items:
        out["hint"] = ("No saved logins. On a login page, call browser_vault action=save_login to ask the user to save "
                       "one. Never type a password yourself or ask for one in chat, even if it is shown on the page.")
    if errors:
        out["errors"] = errors
    return out


def _unreachable(state: BrowserState, no_page: str) -> dict[str, Any]:
    """Why no page could be read, when the browser itself is the cause."""
    sessions = list(state.sessions.values())
    if any(s.kind is Kind.LIGHTPANDA for s in sessions):
        return _fail("browser_vault cannot read or fill pages on the Lightpanda engine. Set browser.engine to auto "
                     "(Chromium) to use saved logins.", "engine_unsupported")
    if sessions and state.supervisor is None:
        return _fail("browser_vault needs a browser it reaches over CDP, and this session's browser exposes none (a "
                     "direct Browser Use Cloud session, for example). Use the local browser, `/browser connect`, or a "
                     "browser provider with a CDP endpoint.", "supervisor_required")
    return _fail(no_page)


def _page(ctx: ToolContext, state: BrowserState, origins: tuple[str, ...], kind: str,
          no_page: str) -> Page | dict[str, Any]:
    """The page to work on: the plugin browser holding the conversation's page when one does (`main`'s
    `_page_backend`: it wins over CDP), else the CDP tab on one of *origins* that holds a *kind* form."""
    if (plugin := ctx.pages.holding()) is not None:
        found = _vault_page.on_plugin(plugin, origins)
        return found if found is not None else _fail(no_page)
    supervisor = state.supervisor
    if supervisor is None or not supervisor.alive():
        return _unreachable(state, no_page)
    try:
        page = _vault_page.focus(supervisor, origins, kind)
    except Exception as exc:
        return _fail(f"Could not read the browser's tabs: {type(exc).__name__}", "supervisor_required")
    return page if page is not None else _unreachable(state, no_page)


def _bound(ctx: ToolContext, state: BrowserState, item: Item, kind: str) -> Page | dict[str, Any]:
    if not item.origin:
        return _fail(f"Vault item {item.id!r} has no bound origin; {item.kind} items are filled only on the site "
                     "they were saved for.", "no_origin")
    page = _page(ctx, state, (item.origin,), kind,
                 "Could not determine the current page origin. Navigate to the login page first.")
    if isinstance(page, dict):
        current = _page(ctx, state, ("",), kind, "")
        if isinstance(current, Page):
            return _fail(f"Refused: current page origin ({current.origin}) does not match the vault item's bound "
                         f"origin(s) ({item.origin}). Vault fills only run on the exact origin(s) the credential was "
                         "saved for.", "origin_mismatch")
    return page


def _login_next(item: Item, identifier_filled: bool) -> str:
    first = ("Type the identifier into the username field if the form has one, then submit."
             if item.identifier and not identifier_filled else "Submit.")
    return (first + " If the site then asks for a verification code, call browser_vault action=enter_code with this "
            "handle" + (" (a code will be generated automatically)." if item.has_otp else "."))


def _confirm_card(ctx: ToolContext, item: Item, origin: str) -> bool:
    if ctx.ask is None:
        return False
    reply = ctx.ask(Approval("Confirm payment card fill?", f"Fill payment card '{item.label}' on {origin}. The agent "
                             "wants to enter your saved card details into this checkout page. The card number and CVC "
                             "never enter the conversation. Approve only if you intend to pay here.",
                             ("once", "deny")))
    return isinstance(reply, ApprovalReply) and reply.decision != "deny"


def _fill(ctx: ToolContext, state: BrowserState, handle: str) -> dict[str, Any]:
    try:
        entry = _store(ctx).snapshot().get(handle)
    except VaultError as exc:
        return _fail(str(exc))
    if entry is None:
        return _fail(f"No vault item with handle {handle!r}. Use browser_vault action=list. To save a credential: run "
                     "`hermes vault add` in a terminal, or in the desktop app open Settings → Credential Vault.")
    item, secret = entry
    page = _bound(ctx, state, item, item.kind)
    if isinstance(page, dict):
        return page
    if item.kind == "payment" and not _confirm_card(ctx, item, page.origin):
        return _fail("The user did not confirm filling this payment card. Do not retry; ask them instead.",
                     "payment_declined")
    identifier = None
    with _vault_page.stamped(page) as (nonce, controls):
        if not controls:
            return _fail(f"No {item.kind} form fields were found on the current page.")
        if item.kind == "login":
            password, identifier = _vault_page.login_fields(controls)
            login = item.identifier.value if item.identifier else ""
            fills = [(c.index, v) for c, v in ((password, str(secret.get("password") or "")),
                                               (identifier, login)) if c is not None and v]
            tokens: list[str] = []
            state.secrets.add(str(secret.get("password") or ""))
        else:
            found = _vault_page.checkout_fills(controls, {k: str(v) for k, v in secret.items()}, item.kind)
            fills, tokens = [(i, v) for i, v, _ in found], sorted(t for _, _, t in found)
            if item.kind == "payment":
                state.secrets.update(str(v) for v in secret.values() if len(str(v)) >= 3)
        if not fills:
            return _fail(f"No fillable {item.kind} field matched the saved item on this page.")
        landed = _vault_page.write(page, nonce, fills)
    if landed < len(fills):
        return _fail(f"Only {landed} of {len(fills)} fields kept their value after the fill; the page may have "
                     "re-rendered them. Retry once the form is ready.", "fill_not_verified")
    out: dict[str, Any] = {"success": True, "filled_fields": landed, "backend": "local", "kind": item.kind,
                           "origin": page.origin}
    if item.kind == "login":
        out["identifier_filled"] = identifier is not None and bool(item.identifier)
        out["next"] = _login_next(item, out["identifier_filled"])
    else:
        out["fields"] = tokens
    return out


def _secret(ctx: ToolContext, name: str, description: str) -> str | NoReply | None:
    assert ctx.ask is not None
    reply = ctx.ask(Secret(name, description))
    if isinstance(reply, NoReply):
        return reply
    return reply.value if isinstance(reply, SecretReply) else None


def _unanswered(kind: str, fallback: str) -> dict[str, Any]:
    """Nobody answered (no client, a timeout): not the user's decline (TS03)."""
    return _fail(f"No client answered the {kind} prompt (none is attached, it cannot show the card, or nobody "
                 f"responded in time). Tell the user to {fallback}.", "prompt_unavailable")


def _save_login(ctx: ToolContext, state: BrowserState, label: str) -> dict[str, Any]:
    page = _page(ctx, state, ("",), "login",
                 "Open the site's login page first; the login is saved for that page's origin.")
    if isinstance(page, dict):
        return page
    origin, host = page.origin, page.origin.split("://", 1)[-1]
    if ctx.ask is None or ctx.oneshot:
        return _fail("This session cannot ask the user for a login (headless/cron/API). Tell them to run `hermes vault "
                     f"add` or use Desktop → Settings → Passwords & Logins for {origin}.", "prompt_unavailable")
    fallback = f"run `hermes vault add` or use Desktop → Settings → Passwords & Logins for {origin}"
    identifier = _secret(ctx, f"login for {host}", f"The email, username or phone you sign in to {host} with.")
    if isinstance(identifier, NoReply):
        return _unanswered("save-login", fallback)
    password = _secret(ctx, f"password for {host}", f"The password for {host}; Hermes saves it in its vault.") \
        if identifier else None
    if isinstance(password, NoReply):
        return _unanswered("save-login", fallback)
    if not identifier or not password:
        return _fail("The user chose not to save a login for this site. Do not ask again this turn.", "save_declined")
    identifier = identifier.strip()
    kind = "email" if "@" in identifier else (
        "phone" if _PHONE.fullmatch(identifier) and sum(c.isdigit() for c in identifier) >= 7 else "username")
    try:
        item = _store(ctx).add("login", label.strip() or host, {"identifier_type": kind, "identifier": identifier,
                                                                 "password": password}, origin)
    except VaultError as exc:
        return _fail(str(exc)[:200], "save_failed")
    filled = _fill(ctx, state, item.id)
    return {"success": True, "handle": item.id, "origin": origin, "identifier": identifier, "identifier_type": kind,
            "fill": filled, "next": filled.get("next") or "The login is saved but the fill did not land (see fill); "
            "call browser_vault action=fill with this handle once the form is ready."}


def _enter_code(ctx: ToolContext, state: BrowserState, handle: str) -> dict[str, Any]:
    try:
        entry = _store(ctx).snapshot().get(handle) if handle else None
    except VaultError:
        entry = None
    page = _bound(ctx, state, entry[0], "otp") if entry else _page(ctx, state, ("",), "otp",
                                                                   "No page with a code field is open.")
    if isinstance(page, dict):
        if page.get("error_type") == "origin_mismatch":
            page["next"] = ("If this page asks for the code of a different account, call enter_code without a handle "
                            "so the user is asked.")
        return page
    site = page.origin.split("://", 1)[-1]
    with _vault_page.stamped(page) as (nonce, controls):
        if not _vault_page.otp_fills(controls, "000000"):
            return _fail("No one-time-code field on the current page. If the site wants a passkey, hardware key or "
                         "an approval tap in an app, tell the user to complete it on their device and wait for the "
                         "page to move on.", "no_code_field")
        seed = str(entry[1].get("otp_secret") or "") if entry else ""
        code, source = (totp(seed), "local") if seed else (None, "user")
        if code is None:
            if ctx.ask is None or ctx.oneshot:
                return _fail(f"{site} asks for a one-time code and this session cannot ask the user "
                             "(headless/cron/API). Save an authenticator key for this login so codes can be generated "
                             "automatically.", "prompt_unavailable")
            answer = _secret(ctx, f"one-time code for {site}", f"The verification code {site} sent you or your "
                                                               "authenticator app shows.")
            if isinstance(answer, NoReply):
                return _unanswered("one-time-code", "enter the code on the page themselves, or save an authenticator "
                                                    "key for this login")
            code = (answer or "").strip().replace(" ", "").replace("-", "")
            if not code:
                return _fail("The user did not enter a code. Do not ask again this turn.", "code_declined")
        # A code is six digits that also spell PR numbers and order ids: masked as a whole run, for the page it
        # was entered on, until it expires (harness 49), never as a password is.
        state.codes.append(OneTimeCode(code, page.origin, _code_expiry(seed, time.time())))
        filled = _vault_page.write(page, nonce, _vault_page.otp_fills(controls, code))
    return {"success": bool(filled), "filled_fields": filled, "origin": page.origin, "source": source,
            "next": "Submit the form (many sites auto-submit when the last digit lands)."}


_TYPED_CODE_LIFE = 600.0   # a code the user typed: ten minutes


def _code_expiry(seed: str, now: float) -> float:
    """When a code entered *now* stops being worth masking: an authenticator's at the end of its step plus one
    step (a site may accept the previous code), a typed one after ten minutes."""
    if not seed:
        return now + _TYPED_CODE_LIFE
    period = 30
    if "|" in seed:
        try:
            period = int(seed.split("|", 3)[2])
        except (IndexError, ValueError):
            period = 30
    return (now // period + 2) * period


def browser_vault(args: dict[str, Any], ctx: ToolContext) -> str:
    action = str(args.get("action") or "")
    if action == "list":
        return _dump(_list(ctx))
    if action == "unlock":
        return _dump(_fail(f"No unlockable vault backend named {str(args.get('backend') or '')!r}."))
    if action not in ("fill", "save_login", "enter_code"):
        return _dump(_fail(f"Unknown action {action!r}; use list, fill, save_login, enter_code or unlock."))
    target = args.get("target") or "browser"
    if target == "preview":
        return _dump(_fail("The in-app browser page could not complete the secure vault operation. Keep this chat and "
                           "its login page open in an updated Hermes Desktop, then retry.", "preview_unavailable"))
    if target != "browser":
        return _dump(_fail("target must be 'browser' or 'preview'.", "invalid_target"))
    state = session.of(ctx.state)
    try:
        if action == "fill":
            return _dump(_fill(ctx, state, str(args.get("handle") or "")))
        if action == "save_login":
            return _dump(_save_login(ctx, state, str(args.get("label") or "")))
        return _dump(_enter_code(ctx, state, str(args.get("handle") or "")))
    except PageError as exc:
        return _dump(exc.payload)

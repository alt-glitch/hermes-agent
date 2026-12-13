"""The page side of browser_vault, over the conversation's CDP supervisor (values travel on its socket,
never in argv, a log or a result), or on a plugin browser that holds the conversation's page (a
`browser_page` backend: Camofox's REST server), whose own transport carries the scripts.

One fill: pick the tab (the one browser_exec drives wins, else the first on the item's origin holding a
form of the item's kind), inspect its controls (stamping each with a per-fill nonce, open shadow roots
included), classify them here, write the values with the page's own value setter plus `input`/`change`
events (what framework-controlled inputs accept) after re-checking the origin inside the page, read
them back, and remove the stamps.
"""

import contextlib
import json
import re
import secrets
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Any

from hermes.tools.browser.supervisor import Supervisor
from hermes.tools.browser.vault.store import ADDRESS_FIELDS, PAYMENT_FIELDS, VaultError, normalize_origin
from hermes.tools.registry.types import PluginPage

_WALK = """const roots = [document]; const all = [];
for (let i = 0; i < roots.length; i++) for (const e of roots[i].querySelectorAll('*')) {
  if (e.shadowRoot) roots.push(e.shadowRoot); all.push(e); }"""
_SHOWN = ("(e) => { const s = getComputedStyle(e); return s.display !== 'none' && s.visibility !== 'hidden' "
          "&& e.getClientRects().length !== 0; }")
PROBES = {
    "login": "input[type=password]",
    "otp": "input[autocomplete=one-time-code], input[name*=otp i], input[name*=code i], input[id*=otp i], "
           "input[id*=code i], input[name*=totp i], input[aria-label*=code i]",
    "payment": "input[autocomplete^=cc-], [name*=card i], [placeholder*=card i], [name*=cvc i], [name*=cvv i]",
    "address": "input[autocomplete^=address-], [autocomplete=postal-code], [name*=address i], [name*=zip i], "
               "[name*=postal i]",
}
_IDENTIFIER = re.compile(r"user|e-?mail|login|phone|mobile|account|identifier|signin", re.IGNORECASE)
_OTP = re.compile(r"otp|one.?time|code|totp|2fa|mfa|token|pin|verif", re.IGNORECASE)
_NAMED = (("cc-number", re.compile(r"card.?(num|no)|cc.?num|^card$|cardnumber", re.I)),
          ("cc-csc", re.compile(r"cvc|cvv|csc|security.?code", re.I)),
          ("cc-exp-month", re.compile(r"exp.*(month|mm)\b|cc.?month", re.I)),
          ("cc-exp-year", re.compile(r"exp.*(year|yy)|cc.?year", re.I)),
          ("cc-name", re.compile(r"(card.?holder|name.?on.?card|cc.?name)", re.I)),
          ("postal-code", re.compile(r"zip|postal|postcode", re.I)),
          ("address-line1", re.compile(r"address.?(line)?.?1|street|^address$", re.I)),
          ("address-line2", re.compile(r"address.?(line)?.?2|apt|suite", re.I)),
          ("address-level2", re.compile(r"city|town", re.I)),
          ("address-level1", re.compile(r"state|province|region", re.I)),
          ("country-name", re.compile(r"country", re.I)))


class PageError(RuntimeError):
    def __init__(self, payload: dict[str, Any]) -> None:
        super().__init__(payload.get("error", ""))
        self.payload = payload


@dataclass(frozen=True, slots=True)
class Page:
    """One page the vault checked the origin of, and the channel it reached it on: a CDP page session on the
    conversation's supervisor, or a plugin browser holding the conversation's page. Every later script of the same
    fill goes to that channel; a plugin page that is gone by then refuses the fill (`main`'s fill pin)."""

    origin: str
    supervisor: Supervisor | None = None
    session: str = ""
    plugin: PluginPage | None = None


# A secret-bearing script on a plugin page answers this instead of throwing, so no page error text, which could
# quote the script, reaches the plugin's error path (`main`'s _PAGE_FILL_FAILED).
_FAILED = "__hermes_vault_script_failed__"
MOVED = {"success": False, "error_type": "supervisor_required",
         "error": "The browser moved to another tab or is reconnecting since the page origin was checked. Nothing was "
                  "written; retry in a moment."}


@dataclass(frozen=True, slots=True)
class Control:
    index: int
    type: str
    autocomplete: str
    text: str                  # name, id, placeholder, aria-label and label text, for the name heuristics
    form: int
    maxlength: int


def probe(kind: str) -> str:
    return f"(() => {{ {_WALK} const shown = {_SHOWN}; return all.some((e) => e.matches({json.dumps(PROBES[kind])}) " \
           "&& shown(e)); })()"


def evaluate(page: Page, expression: str, timeout: float = 10.0, *, secret: bool = False) -> Any:
    """The expression's value on *page*. *secret*: it carries a credential (only the plugin channel treats it
    differently: wrapped so a page exception stays in the page, and every failure in fixed words)."""
    if page.plugin is not None:
        return _on_plugin(page.plugin, expression, secret=secret)
    if page.supervisor is None:
        raise PageError(dict(MOVED))
    reply = page.supervisor.conn.call("Runtime.evaluate", {"expression": expression, "returnByValue": True},
                                      session=page.session, timeout=timeout)
    if reply.get("exceptionDetails"):
        raise PageError({"success": False, "error": "The page script failed."})
    return (reply.get("result") or {}).get("value")


def _on_plugin(plugin: PluginPage, expression: str, *, secret: bool) -> object:
    if not plugin.has_page():
        raise PageError(dict(MOVED))
    if secret:
        expression = f"(() => {{ try {{ return ({expression}); }} catch (_) {{ return {json.dumps(_FAILED)}; }} }})()"
    failed = f"The {plugin.label} browser could not run the vault script"
    try:
        value = plugin.evaluate(expression, secret=secret)
    except RuntimeError as exc:
        detail = "" if secret or not str(exc) else f": {str(exc)[:200]}"
        raise PageError({"success": False, "error_type": "eval_failed", "error": failed + detail}) from None
    if secret and value == _FAILED:
        raise PageError({"success": False, "error_type": "eval_failed", "error": failed})
    return value


def on_plugin(plugin: PluginPage, origins: tuple[str, ...]) -> Page | None:
    """The plugin browser's current page (the one the agent drove there: nothing to focus) when it is on one of
    *origins* (`""` = any http(s) page), else None."""
    page = Page("", plugin=plugin)
    try:
        origin = normalize_origin(str(evaluate(page, "location.href") or ""))
    except VaultError:
        return None
    return replace(page, origin=origin) if "" in origins or origin in origins else None


def focus(supervisor: Supervisor, origins: tuple[str, ...], kind: str) -> Page | None:
    """The tab to fill: the driven tab when it is on one of *origins* (`""` = any http(s) page), else the
    first on them whose page holds a *kind* form."""
    infos = supervisor.conn.call("Target.getTargets").get("targetInfos") or []
    candidates: list[tuple[str, str]] = []
    for info in infos:
        url = str(info.get("url") or "")
        if info.get("type") != "page" or not url.startswith(("http://", "https://")):
            continue
        try:
            origin = normalize_origin(url)
        except VaultError:
            continue
        if "" in origins or origin in origins:
            candidates.append((str(info["targetId"]), origin))
    own = [c for c in candidates if c[0] == supervisor.driven_target]
    for target, origin in own or candidates:
        page = Page(origin, supervisor, supervisor.page_session(target))
        if own or evaluate(page, probe(kind)):
            return page
    return None


_INSPECT = """(() => { %s const shown = %s; const out = []; const forms = [];
  for (const e of all) { if (!/^(INPUT|SELECT|TEXTAREA)$/.test(e.tagName) || !shown(e)) continue;
    const type = (e.tagName === 'INPUT' ? (e.getAttribute('type') || 'text') : e.tagName).toLowerCase();
    if (/^(hidden|submit|button|image|reset|file)$/.test(type)) continue;
    let form = e.form ? forms.indexOf(e.form) : -1;
    if (e.form && form < 0) { forms.push(e.form); form = forms.length - 1; }
    const label = (e.labels && e.labels[0]) ? e.labels[0].textContent : '';
    e.setAttribute('data-hv-' + %s, String(out.length));
    out.push({index: out.length, type, autocomplete: (e.getAttribute('autocomplete') || '').toLowerCase(),
      text: [e.name, e.id, e.getAttribute('placeholder'), e.getAttribute('aria-label'), label]
        .filter(Boolean).join(' '),
      form, maxlength: e.maxLength > 0 ? e.maxLength : 0}); }
  return out; })()"""
_WRITE = """((fills, origin, nonce) => { if (location.origin !== origin) return {refused: 'origin_changed'};
  %s let filled = 0;
  for (const f of fills) {
    const e = all.find((x) => x.getAttribute && x.getAttribute('data-hv-' + nonce) === String(f.index));
    if (!e) continue; e.focus();
    const proto = e.tagName === 'SELECT' ? HTMLSelectElement.prototype : e.tagName === 'TEXTAREA'
      ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(e, f.value);
    e.dispatchEvent(new Event('input', {bubbles: true})); e.dispatchEvent(new Event('change', {bubbles: true}));
    const got = String(e.value), want = String(f.value);
    if (got === want || (e.type === 'tel' && got.replace(/\\D/g, '') === want.replace(/\\D/g, ''))) filled++; }
  return {filled}; })(%s, %s, %s)"""
_UNSTAMP = "(() => { %s for (const e of all) if (e.removeAttribute) e.removeAttribute('data-hv-' + %s); })()"


@contextmanager
def stamped(page: Page) -> Generator[tuple[str, list[Control]]]:
    """The page's visible controls, stamped under a fresh nonce for the length of the block."""
    nonce = secrets.token_hex(8)
    raw = evaluate(page, _INSPECT % (_WALK, _SHOWN, json.dumps(nonce)))
    controls = [Control(int(r["index"]), str(r["type"]), str(r["autocomplete"]), str(r["text"]), int(r["form"]),
                        int(r["maxlength"])) for r in raw or [] if isinstance(r, dict)]
    try:
        yield nonce, controls
    finally:
        with contextlib.suppress(Exception):
            evaluate(page, _UNSTAMP % (_WALK, json.dumps(nonce)))


def write(page: Page, nonce: str, fills: list[tuple[int, str]]) -> int:
    """Write and read back; the count of fields that hold their value. Refuses a page that navigated away."""
    expression = _WRITE % (_WALK, json.dumps([{"index": i, "value": v} for i, v in fills]), json.dumps(page.origin),
                           json.dumps(nonce))
    result = evaluate(page, expression, secret=True)
    if isinstance(result, dict) and result.get("refused") == "origin_changed":
        raise PageError({"success": False, "error_type": "origin_changed",
                         "error": "The page navigated before the fill could run. Nothing was written."})
    return int(result.get("filled", 0)) if isinstance(result, dict) else 0


def login_fields(controls: list[Control]) -> tuple[Control | None, Control | None]:
    """(password field, identifier field). The identifier is the closest matching text box before the
    password in its form; with no password on the page (an identifier-first step), the first match."""
    passwords = [c for c in controls if c.type == "password" and c.autocomplete != "new-password"] or \
        [c for c in controls if c.type == "password"]
    password = passwords[0] if passwords else None
    boxes = [c for c in controls if c.type in ("text", "email", "tel", "") and (
        c.autocomplete in ("username", "email", "tel") or c.type in ("email", "tel") or _IDENTIFIER.search(c.text))]
    if password is not None:
        before = [c for c in boxes if c.index < password.index and c.form == password.form]
        return password, before[-1] if before else None
    return None, boxes[0] if boxes else None


def otp_fills(controls: list[Control], code: str) -> list[tuple[int, str]]:
    boxes = [c for c in controls if c.type in ("text", "tel", "number", "") and (
        c.autocomplete == "one-time-code" or _OTP.search(c.text) or c.maxlength == 1)]
    singles = [c for c in boxes if c.maxlength == 1]
    if len(singles) >= len(code) > 1:
        return [(c.index, ch) for c, ch in zip(singles, code, strict=False)]
    return [(boxes[0].index, code)] if boxes else []


def checkout_fills(controls: list[Control], secret: dict[str, str], kind: str) -> list[tuple[int, str, str]]:
    """(index, value, autocomplete token) for every field of a card or address the page has."""
    tokens = {token: secret[field] for field, token in (PAYMENT_FIELDS if kind == "payment" else ADDRESS_FIELDS).items()
              if secret.get(field)}
    out: list[tuple[int, str, str]] = []
    taken: set[str] = set()
    for control in controls:
        token = control.autocomplete if control.autocomplete in tokens else next(
            (t for t, rx in _NAMED if t in tokens and rx.search(control.text)), None)
        if token and token not in taken:
            taken.add(token)
            out.append((control.index, tokens[token], token))
    return out

"""browser_vault against a real Chromium: a saved login fills a page served on loopback and the
password never comes back in any later browser result; a fill is refused on another origin; save_login
asks the user (an answer saves an encrypted item and fills it, no answer is not a decline, a decline
is); enter_code types the authenticator's current code; a card needs the user's approval."""

import json
import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_tools_browser_exec import CHROME, _ctx

from hermes.tools.browser import browser_exec, browser_vault
from hermes.tools.browser.vault.store import Identifier, VaultStore, totp
from hermes.tools.questions.types import (
    ApprovalReply,
    NoReply,
    Outcome,
    Question,
    Reply,
    Secret,
    SecretPurpose,
    SecretReply,
)
from hermes.tools.registry.types import ToolContext

pytestmark = [pytest.mark.platforms("linux"), pytest.mark.skipif(not CHROME.is_file(), reason="no Chromium here")]
PAGES = {
    "/login": b"<title>login</title><form><input type=email name=email placeholder=Email>"
              b"<input type=password name=pw autocomplete=current-password><button>Go</button></form>",
    "/otp": b"<title>2fa</title><form><input name=code autocomplete=one-time-code inputmode=numeric></form>",
    "/pay": b"<title>pay</title><form><input autocomplete=cc-number name=n><input autocomplete=cc-csc name=c>"
            b"<input autocomplete=cc-exp-month name=m><input autocomplete=cc-exp-year name=y></form>",
}
PASSWORD = "hunter2-Correct-Horse-Battery"


@pytest.fixture
def site() -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = PAGES.get(self.path, b"<title>other</title>")
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _vault(ctx: ToolContext, **args: Any) -> dict[str, Any]:
    return json.loads(browser_vault(args, ctx))


def _open(ctx: ToolContext, url: str) -> None:
    assert json.loads(browser_exec({"code": f"new_tab({url!r})\nwait_for_load()\nprint('ok')"}, ctx))["success"]


def _values(ctx: ToolContext) -> str:
    code = "print(js('[...document.querySelectorAll(\"input\")].map(e => e.value).join(\"|\")'))"
    return json.loads(browser_exec({"code": code}, ctx))["output"].strip()


def _asker(replies: list[Reply], seen: list[Question]) -> Callable[[Question], Reply]:
    def ask(question: Question) -> Reply:
        seen.append(question)
        return replies.pop(0)
    return ask


def test_a_saved_login_fills_and_stays_masked(tmp_path: Path, site: str) -> None:
    ctx = _ctx(tmp_path)
    store = VaultStore(ctx.home.path)
    item = store.add("login", "Test site", {"identifier_type": "email", "identifier": "me@example.com",
                                            "password": PASSWORD}, site)
    other = store.add("login", "Elsewhere", {"identifier_type": "username", "identifier": "x", "password": "p" * 12},
                      "https://elsewhere.example")
    try:
        listed = _vault(ctx, action="list")
        assert [i["handle"] for i in listed["items"]] == [item.id, other.id]
        assert listed["items"][0] == {"handle": item.id, "backend": "local", "label": "Test site", "kind": "login",
                                      "origin": site, "available": True, "identifier": "me@example.com",
                                      "identifier_type": "email"}
        _open(ctx, site + "/login")
        filled = _vault(ctx, action="fill", handle=item.id)
        assert filled == {"success": True, "filled_fields": 2, "backend": "local", "kind": "login", "origin": site,
                          "identifier_filled": True, "next": "Submit. If the site then asks for a verification code, "
                          "call browser_vault action=enter_code with this handle."}
        shown = _values(ctx)
        assert shown.startswith("me@example.com|") and PASSWORD not in shown     # in the page, never in a result
        mismatch = _vault(ctx, action="fill", handle=other.id)
        assert mismatch["error_type"] == "origin_mismatch" and mismatch["error"].startswith(
            f"Refused: current page origin ({site}) does not match the vault item's bound origin(s) "
            "(https://elsewhere.example).")
        assert PASSWORD.encode() not in (ctx.home.path / "vault" / "vault.json.enc").read_bytes()
    finally:
        ctx.state.close()


def test_save_login_asks_and_tells_no_answer_from_a_decline(tmp_path: Path, site: str) -> None:
    seen: list[Question] = []
    ctx = _ctx(tmp_path)
    try:
        _open(ctx, site + "/login")
        silent = replace(ctx, ask=_asker([NoReply(Outcome.TIMED_OUT)], seen))
        assert _vault(silent, action="save_login")["error_type"] == "prompt_unavailable"
        declined = replace(ctx, ask=_asker([SecretReply(None)], seen))
        assert _vault(declined, action="save_login")["error_type"] == "save_declined"
        answered = replace(ctx, ask=_asker([SecretReply("me@example.com"), SecretReply(PASSWORD)], seen))
        saved = _vault(answered, action="save_login", label="Mine")
        assert saved["success"] and saved["identifier_type"] == "email" and saved["fill"]["filled_fields"] == 2
        host = site.split("://", 1)[1]
        # Each asks what it is for and the page's host (a phone words it as main's vault.save_login request).
        assert [(type(q), q.purpose, q.site) for q in seen if isinstance(q, Secret)] == [
            (Secret, SecretPurpose.SAVE_LOGIN, host)] * 3 + [(Secret, SecretPurpose.SAVE_LOGIN_PASSWORD, host)]
        assert len(seen) == 4
        (item,) = VaultStore(ctx.home.path).items()
        assert (item.label, item.origin, item.identifier) == ("Mine", site, Identifier("me@example.com", "email"))
        assert VaultStore(ctx.home.path).snapshot()[item.id][1] == {"password": PASSWORD}
        assert json.loads(browser_vault({"action": "save_login"}, replace(ctx, ask=None)))["error_type"] == \
            "prompt_unavailable"
    finally:
        ctx.state.close()


def test_enter_code_types_the_authenticator_code(tmp_path: Path, site: str) -> None:
    ctx = _ctx(tmp_path)
    seed = "JBSWY3DPEHPK3PXP"
    item = VaultStore(ctx.home.path).add("login", "2fa", {"identifier_type": "username", "identifier": "me",
                                                          "password": PASSWORD, "otp_secret": seed}, site)
    try:
        _open(ctx, site + "/otp")
        entered = _vault(ctx, action="enter_code", handle=item.id)
        assert entered["success"] and entered["source"] == "local" and entered["filled_fields"] == 1
        assert totp(seed) not in _values(ctx)        # in the page, masked in every result
    finally:
        ctx.state.close()


def test_a_typed_code_is_masked_as_a_whole_run_and_leaves_numbers_that_contain_it(tmp_path: Path, site: str) -> None:
    """Six digits are not a password (harness invariant 49): `main` masks a vault code as a substring in every later
    browser result, so `PR #1482913` lost its digits. Here only the code standing alone is masked."""
    seen: list[Question] = []
    ctx = _ctx(tmp_path)
    try:
        _open(ctx, site + "/otp")
        typed = replace(ctx, ask=_asker([SecretReply("482 913")], seen))
        entered = _vault(typed, action="enter_code")
        assert entered["success"] and entered["source"] == "user" and entered["filled_fields"] == 1
        printed = json.loads(browser_exec({"code": "print('PR #1482913, order 4829130, code 482913.')"}, ctx))
        assert printed["output"].strip() == "PR #1482913, order 4829130, code «redacted-secret»."
        assert "482913" not in _values(ctx)          # the field itself still never comes back
    finally:
        ctx.state.close()


def test_enter_code_without_an_authenticator_key_asks_the_user(tmp_path: Path, site: str) -> None:
    seen: list[Question] = []
    ctx = _ctx(tmp_path)
    try:
        _open(ctx, site + "/otp")
        entered = _vault(replace(ctx, ask=_asker([SecretReply("123 456")], seen)), action="enter_code")
        assert entered["success"] and entered["source"] == "user" and entered["filled_fields"] == 1
        host = site.split("://", 1)[1]
        (asked,) = seen
        assert isinstance(asked, Secret)
        assert (asked.name, asked.purpose, asked.site) == (f"one-time code for {host}", SecretPurpose.ONE_TIME_CODE,
                                                           host)
        assert "123456" not in _values(ctx)          # in the page, masked in every result
    finally:
        ctx.state.close()


def test_a_card_needs_the_users_approval(tmp_path: Path, site: str) -> None:
    ctx = _ctx(tmp_path)
    card = VaultStore(ctx.home.path).add("payment", "Visa", {"card_number": "4242424242424242", "cvc": "123",
                                                             "exp_month": "12", "exp_year": "2030"}, site)
    seen: list[Question] = []
    try:
        _open(ctx, site + "/pay")
        refused = _vault(replace(ctx, ask=_asker([ApprovalReply("deny")], seen)), action="fill", handle=card.id)
        assert refused["error_type"] == "payment_declined"
        filled = _vault(replace(ctx, ask=_asker([ApprovalReply("once")], seen)), action="fill", handle=card.id)
        assert filled["fields"] == ["cc-csc", "cc-exp-month", "cc-exp-year", "cc-number"]
        assert "4242424242424242" not in _values(ctx)
    finally:
        ctx.state.close()


def test_without_a_browser(tmp_path: Path) -> None:
    ctx = _ctx(tmp_path)
    assert _vault(ctx, action="list")["hint"].startswith("No saved logins.")
    assert _vault(ctx, action="unlock", backend="onepassword") == {
        "success": False, "error": "No unlockable vault backend named 'onepassword'."}
    missing = _vault(ctx, action="fill", handle="vault_nope")["error"]
    assert missing.startswith("No vault item with handle 'vault_nope'.")
    assert _vault(ctx, action="bogus")["error"] == (
        "Unknown action 'bogus'; use list, fill, save_login, enter_code or unlock.")

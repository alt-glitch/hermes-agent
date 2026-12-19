"""Claude Code's login in the macOS Keychain, through a stand-in `security` program (this host has no
Keychain): read as `main` reads it (the fresher of the Keychain item and the file), refreshed with the
rotated pair written back into the item that held the spent one (metadata kept), and a refresh refused
when the item cannot be read while the token is Claude Code's (`main`'s
`claude_code_keychain_blocks_refresh`, #123184).

The stand-in keeps one item in a JSON file and answers `find-generic-password -s S -g` (attributes on
stdout, `password: ...` on stderr, exit 44 when there is none) and `-i` with an `add-generic-password -U
... -X <hex>` line on stdin, as Apple's program does. On a Mac, check by hand with
`security find-generic-password -s "Claude Code-credentials" -g` before and after `hermes auth status anthropic`.
"""

import json
import sys
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest

from hermes.model.credentials import AuthStore, GrantRef, RefreshUnavailable, refresh
from hermes.model.credentials.keychain import Keychain, Unreadable
from hermes.model.credentials.login.flow import transport
from hermes.model.credentials.oauth import Places, TokenRequest
from hermes.model.credentials.seed import Sources
from hermes.model.credentials.singletons import claude_code_login

SECURITY = r'''
import json, os, sys
store = os.environ["KEYCHAIN_FILE"]
item = json.load(open(store)) if os.path.exists(store) else None
if os.environ.get("KEYCHAIN_BROKEN"):
    sys.exit(36)
if sys.argv[1:2] == ["find-generic-password"]:
    if item is None:
        sys.exit(44)
    print('keychain: "/Users/u/Library/Keychains/login.keychain-db"')
    print('    "acct"<blob>="' + item["account"] + '"')
    print('    "svce"<blob>="Claude Code-credentials"')
    print('password: "' + item["secret"] + '"', file=sys.stderr)
    sys.exit(0)
if sys.argv[1:2] == ["-i"]:
    line = sys.stdin.read().split()
    account = line[line.index("-a") + 1].strip('"')
    secret = bytes.fromhex(line[line.index("-X") + 1]).decode()
    json.dump({"account": account, "secret": secret}, open(store, "w"))
    sys.exit(0)
sys.exit(1)
'''
NOW_MS = int(time.time() * 1000)


@pytest.fixture
def keychain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Keychain:
    program = tmp_path / "bin" / "security"
    program.parent.mkdir()
    program.write_text(f"#!{sys.executable}\n{SECURITY}")
    program.chmod(0o755)
    monkeypatch.setenv("KEYCHAIN_FILE", str(tmp_path / "item.json"))
    return Keychain(program=str(program))


def put_item(tmp_path: Path, record: dict, **meta: object) -> None:
    payload = {"claudeAiOauth": {**record, **meta}}
    (tmp_path / "item.json").write_text(json.dumps({"account": "Claude Code", "secret": json.dumps(payload)}))


def put_file(user_home: Path, record: dict) -> None:
    (user_home / ".claude").mkdir(parents=True, exist_ok=True)
    (user_home / ".claude" / ".credentials.json").write_text(json.dumps({"claudeAiOauth": record}))


def test_no_item_is_none_and_a_broken_one_is_unreadable(tmp_path: Path, keychain: Keychain,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    assert keychain.find() is None
    put_item(tmp_path, {"accessToken": "a", "refreshToken": "r", "expiresAt": NOW_MS + 3_600_000})
    assert keychain.find().account == "Claude Code"
    monkeypatch.setenv("KEYCHAIN_BROKEN", "1")
    with pytest.raises(Unreadable):
        keychain.find()


def test_the_fresher_copy_is_read(tmp_path: Path, keychain: Keychain) -> None:
    user = tmp_path / "user"
    put_file(user, {"accessToken": "file-token", "refreshToken": "rf", "expiresAt": NOW_MS - 1000})
    put_item(tmp_path, {"accessToken": "keychain-token", "refreshToken": "rk", "expiresAt": NOW_MS + 3_600_000})
    sources = Sources({}, {}, tmp_path / "home", user, keychain)
    assert claude_code_login(sources)["accessToken"] == "keychain-token"
    assert claude_code_login(Sources({}, {}, tmp_path / "home", user, None))["accessToken"] == "file-token"


class TokenEndpoint:
    def __init__(self) -> None:
        self.bodies: list[dict] = []
        endpoint = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                try:
                    endpoint.bodies.append(json.loads(raw))
                except ValueError:
                    endpoint.bodies.append({k: v[0] for k, v in parse_qs(raw.decode()).items()})
                data = json.dumps({"access_token": "new-access", "refresh_token": "new-refresh",
                                   "expires_in": 3600}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: object) -> None:
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=self.server.serve_forever, daemon=True).start()

    def post(self, request: TokenRequest):
        moved = f"http://127.0.0.1:{self.server.server_address[1]}{urlsplit(request.url).path}"
        return transport()(TokenRequest(moved, request.headers, request.body, request.timeout))


@pytest.fixture
def endpoint() -> Iterator[TokenEndpoint]:
    """The token endpoint, stopped when the test ends (its serving thread outlived every run before)."""
    served = TokenEndpoint()
    yield served
    served.server.shutdown()
    served.server.server_close()


def claude_row(home: Path) -> AuthStore:
    home.mkdir(parents=True, exist_ok=True)
    (home / "auth.json").write_text(json.dumps({"version": 1, "providers": {}, "credential_pool": {"anthropic": [
        {"id": "cc0001", "label": "claude_code", "auth_type": "oauth", "priority": 0, "source": "claude_code",
         "access_token": "", "base_url": "https://api.anthropic.com"}]}}))
    return AuthStore.at(home)


def test_a_refresh_writes_the_rotated_pair_back_into_the_item(tmp_path: Path, keychain: Keychain,
                                                               endpoint: TokenEndpoint) -> None:
    user = tmp_path / "user"
    user.mkdir()
    put_item(tmp_path, {"accessToken": "old", "refreshToken": "spent-me", "expiresAt": NOW_MS - 1000},
             subscriptionType="max")
    store = claude_row(tmp_path / "home")
    grant = refresh(store, GrantRef("anthropic", "cc0001"), endpoint.post, force=True,
                    places=Places(tmp_path / "home", user, {}, keychain))
    assert grant.access_token == "new-access" and [b["refresh_token"] for b in endpoint.bodies] == ["spent-me"]
    record = keychain.find().payload["claudeAiOauth"]
    assert (record["accessToken"], record["refreshToken"], record["subscriptionType"]) == ("new-access",
                                                                                           "new-refresh", "max")
    assert json.loads((user / ".claude" / ".credentials.json").read_text())["claudeAiOauth"]["refreshToken"] == \
        "new-refresh"


def test_an_unreadable_item_blocks_spending_claude_codes_token(tmp_path: Path, keychain: Keychain,
                                                               monkeypatch: pytest.MonkeyPatch,
                                                               endpoint: TokenEndpoint) -> None:
    user = tmp_path / "user"
    put_file(user, {"accessToken": "old", "refreshToken": "claude-codes", "expiresAt": NOW_MS - 1000})
    put_item(tmp_path, {"accessToken": "old", "refreshToken": "claude-codes", "expiresAt": NOW_MS - 1000})
    monkeypatch.setenv("KEYCHAIN_BROKEN", "1")
    store = claude_row(tmp_path / "home")
    with pytest.raises(RefreshUnavailable):
        refresh(store, GrantRef("anthropic", "cc0001"), endpoint.post, force=True,
                places=Places(tmp_path / "home", user, {}, keychain))
    assert endpoint.bodies == []

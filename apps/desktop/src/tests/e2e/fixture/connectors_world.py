"""A local connector gateway and Nous Portal connector API for the desktop's hosted-app E2E: one app ("docs",
Documents) connected with one account and five tools (two read, two write, one destructive), the member policy
kept in memory with a revision that moves on every write, and an account that can be removed. Signs the home given
as the first argument in to it (a managed-tools login) and points the home's CONNECTOR_GATEWAY_URL at it, prints
{"portal": url}, and stops when stdin closes. GET /__seen lists the writes that reached it. A second argument
`no-accounts` makes the Portal's account list fail (503) while the gateway still reports the app connected;
`not-connected` starts with no account (the app listed, not connected)."""

import base64
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

TOOLS = [
    {"slug": "DOCS_LIST", "name": "List documents", "description": "List documents in a folder.", "facet": "read"},
    {"slug": "DOCS_READ", "name": "Read a document", "description": "Read one document.", "facet": "read"},
    {"slug": "DOCS_CREATE", "name": "Create a document", "description": "Create a document.", "facet": "write"},
    {"slug": "DOCS_EDIT", "name": "Edit a document", "description": "Edit a document.", "facet": "write"},
    {"slug": "DOCS_DELETE", "name": "Delete a document", "description": "Delete a document.", "facet": "destructive"},
]


def _token() -> str:
    def part(value: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part({'exp': int(time.time()) + 7200, 'managed_tools': True})}.sig"


class World:
    def __init__(self, *, accounts: bool = True) -> None:
        self.lock = threading.Lock()
        self.accounts_answer = accounts
        self.revision = 1
        self.member: dict[str, Any] = {"mode": "unrestricted"}
        self.accounts = [{"connectionId": "doc-1", "connector": "docs", "label": "Work", "alias": "project",
                          "status": "active", "active": True}]
        self.seen: list[dict[str, Any]] = []
        world = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _reply(self, body: Any, status: int = 200) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _answer(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"null") if length else None
                with world.lock:
                    status, reply = world.answer(self.command, self.path, body)
                self._reply(reply, status)

            do_GET = do_PUT = do_POST = do_DELETE = _answer

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def answer(self, method: str, path: str, body: Any) -> tuple[int, Any]:
        if path == "/__seen":
            return 200, self.seen
        if method != "GET":
            self.seen.append({"method": method, "path": path, "body": body})
        live = [row for row in self.accounts if row["status"] == "active"]
        match method, path:
            case "GET", "/v1/connectors?limit=50":
                return 200, {"items": [{"connector": "docs", "connected": bool(live)}]}
            case "GET", "/api/v1/connectors/catalog":
                return 200, {"connectors": [{"slug": "docs", "name": "Documents", "category": "Office",
                                             "description": "Read and edit documents"}]}
            case "GET", "/api/v1/connectors/accounts":
                return (200, {"accounts": live}) if self.accounts_answer else (503, {"error": "unavailable"})
            case "DELETE", "/api/v1/connectors/accounts/doc-1":
                self.accounts[0] = {**self.accounts[0], "status": "removed", "active": False}
                return 200, self.accounts[0]
            case "GET", "/api/v1/connectors/policy":
                effective = {**self.member, "revision": f"v{self.revision}"}
                return 200, {"layers": [{"kind": "member", "body": self.member}], "effective": effective}
            case "PUT", "/api/v1/connectors/policy":
                rules = {key: value for key, value in body.items() if key != "scope"}
                # The Portal keeps a tool list as {"disable": [...]} (what the policy read returns).
                if isinstance(rules.get("tools"), dict):
                    rules["tools"] = {app: {"disable": names} for app, names in rules["tools"].items()}
                self.member = {"mode": self.member.get("mode", "unrestricted"), **rules}
                if "disabledConnectors" in rules and self.member["mode"] == "unrestricted":
                    self.member["mode"] = "deny"
                self.revision += 1
                return 200, {"revision": f"v{self.revision}"}
            case "GET", "/api/v1/connectors/docs/tools":
                return 200, {"connector": "docs", "tools": TOOLS}
        return 404, {"error": f"no route {method} {path}"}

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def main() -> None:
    home = Path(sys.argv[1])
    world = World(accounts=sys.argv[2:3] != ["no-accounts"])
    if sys.argv[2:3] == ["not-connected"]:
        world.accounts = []
    try:
        (home / "auth.json").write_text(json.dumps({"version": 1, "active_provider": "nous", "providers": {"nous": {
            "access_token": _token(), "token_type": "Bearer", "expires_at": "2099-01-01T00:00:00+00:00",
            "portal_base_url": world.url, "inference_base_url": f"{world.url}/v1", "client_id": "hermes-cli"}}}))
        with (home / ".env").open("a", encoding="utf-8") as env:
            env.write(f"\nCONNECTOR_GATEWAY_URL={world.url}\n")
        print(json.dumps({"portal": world.url}), flush=True)
        sys.stdin.read()
    finally:
        world.close()


if __name__ == "__main__":
    main()

"""A local stand-in for an IRC server: registration (NICK/USER, 001, 433 for taken nicks), PING,
JOIN, and PRIVMSG relayed from a scripted user. Every line the bot sends is recorded.
"""
from __future__ import annotations

import socketserver
import threading
import time
from collections.abc import Callable


class StandIn:
    def __init__(self, taken: tuple[str, ...] = ()) -> None:
        self.taken = set(taken)
        self.lock = threading.Lock()
        self.received: list[str] = []
        self.clients: list[socketserver.StreamRequestHandler] = []
        self.nick = ""
        standin = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                with standin.lock:
                    standin.clients.append(self)
                user = welcomed = False
                while raw := self.rfile.readline():
                    line = raw.decode().rstrip("\r\n")
                    with standin.lock:
                        standin.received.append(line)
                    verb, _, rest = line.partition(" ")
                    if verb == "NICK" and rest in standin.taken:
                        self.say(f":irc.test 433 * {rest} :Nickname is already in use")
                    elif verb == "NICK":
                        standin.nick = rest
                    if verb == "USER":
                        user = True
                    if verb in ("NICK", "USER") and user and standin.nick and not welcomed:
                        welcomed = True
                        self.say(f":irc.test 001 {standin.nick} :Welcome")
                        self.say(":irc.test PING :keepalive")
                    elif verb == "QUIT":
                        return

            def say(self, line: str) -> None:
                self.wfile.write((line + "\r\n").encode())
                self.wfile.flush()

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def says(self, nick: str, target: str, text: str) -> None:
        with self.lock:
            client = self.clients[-1]
        client.say(f":{nick}!{nick}@host PRIVMSG {target} :{text}")

    def privmsgs(self) -> list[str]:
        with self.lock:
            return [line for line in self.received if line.startswith("PRIVMSG ")]

    def lines(self) -> list[str]:
        with self.lock:
            return list(self.received)

    def wait(self, condition: Callable[[], object], timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(0.05)
        raise AssertionError("the stand-in never saw what the test waited for")

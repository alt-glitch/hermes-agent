"""A local stand-in for the Telegram Bot API: enough of it to run a real gateway against.

It keeps updates for `getUpdates` (long polling with `offset`, as Telegram does: updates before
the offset are dropped, the rest are returned again until acknowledged), records every call, and
can be told to answer a method's next calls with an error (`refuse`).
"""

import email.parser
import email.policy
import json
import threading
import time
import urllib.parse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class StandIn:
    def __init__(self, token: str, bot_id: int = 999, username: str = "hermes_test_bot") -> None:
        self.token = token
        self.me = {"id": bot_id, "is_bot": True, "first_name": "Hermes", "username": username}
        self.lock = threading.Condition()
        self.updates: list[dict[str, Any]] = []
        self.delivered: list[dict[str, Any]] = []
        self.next_update = 1
        self.next_message = 100
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.stamps: list[float] = []   # when each of `calls` arrived (monotonic)
        self.messages: dict[tuple[str, int], dict[str, Any]] = {}
        self.refusals: dict[str, deque[dict[str, Any]]] = {}
        self.files: dict[str, bytes] = {}   # file_id -> bytes (`getFile` + `/file/bot<token>/<path>`)
        self.file_paths: dict[str, str] = {}   # file_id -> `file_path` when not a photo's `photos/<id>.png`
        self.download_seconds = 0.0   # how long each file download takes: a slow network, as the platform's input
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # --- what a test does ---------------------------------------------------------------------

    def user_says(self, text: str, *, chat: int = 111, chat_type: str = "private", user: int = 111,
                  thread: int | None = None, forum: bool = False, reply_to: int | None = None,
                  photo: bytes | None = None, album: str | None = None) -> int:
        """A user's message; with *photo*, a photo whose caption is *text*, as Telegram sends one
        (sizes smallest first, each a `file_id` the bot fetches through `getFile`); with *album*, one item of
        that album (`media_group_id`: Telegram sends each item of an album as its own message)."""
        with self.lock:
            message_id = self.next_message
            self.next_message += 1
            body: dict[str, Any] = {"text": text}
            if photo is not None:
                file_id = f"photo-{message_id}"
                self.files[file_id] = photo
                body = {"caption": text, "photo": [
                    {"file_id": f"{file_id}-thumb", "file_unique_id": f"u{message_id}t", "width": 90, "height": 90,
                     "file_size": len(photo)},
                    {"file_id": file_id, "file_unique_id": f"u{message_id}", "width": 800, "height": 800,
                     "file_size": len(photo)}]}
                self.files[f"{file_id}-thumb"] = photo
                if not text:
                    del body["caption"]
                if album is not None:
                    body["media_group_id"] = album
            message: dict[str, Any] = {
                "message_id": message_id, "date": int(time.time()), **body,
                "from": {"id": user, "is_bot": False, "first_name": "Alice"},
                "chat": {"id": chat, "type": chat_type, **({"title": "Team"} if chat_type != "private"
                                                           else {"first_name": "Alice"}),
                         **({"is_forum": True} if forum else {})}}
            if thread is not None:
                message["message_thread_id"] = thread
                message["is_topic_message"] = True
            if reply_to is not None:
                message["reply_to_message"] = {"message_id": reply_to, "text": "earlier", "date": int(time.time()),
                                               "chat": message["chat"]}
            self.updates.append({"update_id": self.next_update, "message": message})
            self.next_update += 1
            self.lock.notify_all()
            return message_id

    def user_sends(self, kind: str, data: bytes, *, mime: str | None, name: str | None, caption: str = "",
                   chat: int = 111, user: int = 111, extension: str = "", sticker: dict[str, Any] | None = None
                   ) -> int:
        """A user's file as Telegram sends one: *kind* is the message field (`voice`, `audio`, `video`,
        `document`, `sticker`), the object carrying a `file_id` the bot fetches through `getFile`, whose
        `file_path` ends in *extension*. *sticker*: fields of a sticker over the defaults (a still one,
        emoji 😀, its own `file_unique_id`), e.g. the same `file_unique_id` again, a `set_name`."""
        with self.lock:
            message_id = self.next_message
            self.next_message += 1
            file_id = f"{kind}-{message_id}"
            self.files[file_id] = data
            self.file_paths[file_id] = f"{kind}s/{file_id}{extension}"
            item: dict[str, Any] = {"file_id": file_id, "file_unique_id": f"u{message_id}", "file_size": len(data)}
            if mime is not None:
                item["mime_type"] = mime
            if name is not None:
                item["file_name"] = name
            if kind in ("voice", "audio", "video"):
                item["duration"] = 3
            if kind in ("video", "sticker"):
                item |= {"width": 512, "height": 512}
            if kind == "sticker":
                item |= {"type": "regular", "is_animated": False, "is_video": False, "emoji": "😀"} | (sticker or {})
            message: dict[str, Any] = {
                "message_id": message_id, "date": int(time.time()), kind: item,
                "from": {"id": user, "is_bot": False, "first_name": "Alice"},
                "chat": {"id": chat, "type": "private", "first_name": "Alice"}}
            if caption:
                message["caption"] = caption
            self.updates.append({"update_id": self.next_update, "message": message})
            self.next_update += 1
            self.lock.notify_all()
            return message_id

    def user_shares_location(self, latitude: float, longitude: float, *, venue: dict[str, str] | None = None,
                             live_period: int | None = None) -> int:
        """A location pin (`location`), a place (`venue`: its title and address around the pin), or the start of
        a live location (*live_period* seconds), as Telegram sends each."""
        with self.lock:
            message_id = self.next_message
            self.next_message += 1
            location: dict[str, Any] = {"latitude": latitude, "longitude": longitude}
            if live_period is not None:
                location["live_period"] = live_period
            message: dict[str, Any] = {
                "message_id": message_id, "date": int(time.time()), "location": location,
                "from": {"id": 111, "is_bot": False, "first_name": "Alice"},
                "chat": {"id": 111, "type": "private", "first_name": "Alice"}}
            if venue is not None:
                message["venue"] = {"location": location, **venue}
            self.updates.append({"update_id": self.next_update, "message": message})
            self.next_update += 1
            self.lock.notify_all()
            return message_id

    def location_moves(self, message_id: int, latitude: float, longitude: float, *, after: int,
                       live: bool = True) -> None:
        """Telegram editing a live location *after* seconds into the share (`edited_message`); `live=False` is
        the share stopping (the last edit carries no `live_period`)."""
        with self.lock:
            original = next(u for u in self.delivered if u.get("message", {}).get("message_id") == message_id)
            message = dict(original["message"])
            location = {"latitude": latitude, "longitude": longitude, **({"live_period": 900} if live else {})}
            message |= {"location": location, "edit_date": message["date"] + after}
            self.updates.append({"update_id": self.next_update, "edited_message": message})
            self.next_update += 1
            self.lock.notify_all()

    def user_presses(self, message_id: int, data: str, *, chat: int = 111, user: int = 111) -> None:
        """A user's press of an inline button under the bot's message *message_id* (a `callback_query`)."""
        with self.lock:
            sent = self.messages.get((str(chat), message_id), {})
            message = {"message_id": message_id, "date": int(time.time()), "text": sent.get("text", ""),
                       "from": {"id": self.me["id"], "is_bot": True, "first_name": "Hermes"},
                       "chat": {"id": chat, "type": "private", "first_name": "Alice"}}
            query = {"id": f"q{self.next_update}", "chat_instance": "ci", "data": data, "message": message,
                     "from": {"id": user, "is_bot": False, "first_name": "Alice"}}
            self.updates.append({"update_id": self.next_update, "callback_query": query})
            self.next_update += 1
            self.lock.notify_all()

    def replay(self, message_id: int) -> None:
        """Telegram sends an update it already sent again (as after an unacknowledged poll)."""
        with self.lock:
            original = next(u for u in self.delivered if u["message"]["message_id"] == message_id)
            self.updates.append({"update_id": self.next_update, "message": original["message"]})
            self.next_update += 1
            self.lock.notify_all()

    def refuse(self, method: str, error_code: int, description: str, retry_after: int | None = None) -> None:
        reply: dict[str, Any] = {"ok": False, "error_code": error_code, "description": description}
        if retry_after is not None:
            reply["parameters"] = {"retry_after": retry_after}
        with self.lock:
            self.refusals.setdefault(method, deque()).append(reply)

    def sent(self, method: str = "sendMessage") -> list[dict[str, Any]]:
        with self.lock:
            return [params for name, params in self.calls if name == method]

    def wait(self, check: Any, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        with self.lock:
            while not check():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"not reached; calls: {[c for c in self.calls if c[0] != 'getUpdates']}")
                self.lock.wait(min(remaining, 0.2))

    # --- the API --------------------------------------------------------------------------------

    def _api(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            self.calls.append((method, params))
            self.stamps.append(time.monotonic())
            self.lock.notify_all()
            queued = self.refusals.get(method)
            if queued:
                return queued.popleft()
        if method == "getMe":
            return {"ok": True, "result": self.me}
        if method == "getUpdates":
            return {"ok": True, "result": self._poll(params)}
        if method == "getFile":
            file_id = str(params.get("file_id"))
            if file_id not in self.files:
                return {"ok": False, "error_code": 400, "description": "Bad Request: invalid file_id"}
            return {"ok": True, "result": {"file_id": file_id, "file_unique_id": f"u-{file_id}",
                                           "file_size": len(self.files[file_id]),
                                           "file_path": self.file_paths.get(file_id, f"photos/{file_id}.png")}}
        if method in _SENDS:
            with self.lock:
                message_id = self.next_message
                self.next_message += 1
                self.messages[(str(params["chat_id"]), message_id)] = dict(params)
                self.lock.notify_all()
            chat = str(params["chat_id"])
            return {"ok": True, "result": {"message_id": message_id, "date": int(time.time()),
                                           "chat": {"id": int(chat) if chat.lstrip("-").isdigit() else chat,
                                                    "type": "private" if not chat.startswith("-") else "supergroup"},
                                           "text": params.get("text")}}
        if method == "sendMediaGroup":   # an album: one message per item, as Telegram answers it
            media = params.get("media")
            sent = []
            for item in media if isinstance(media, list) else []:
                with self.lock:
                    message_id = self.next_message
                    self.next_message += 1
                    self.messages[(str(params["chat_id"]), message_id)] = {"media": item}
                chat = str(params["chat_id"])
                sent.append({"message_id": message_id, "date": int(time.time()),
                             "chat": {"id": int(chat) if chat.lstrip("-").isdigit() else chat, "type": "private"}})
            return {"ok": True, "result": sent}
        if method == "editMessageText":
            key = (str(params["chat_id"]), int(params["message_id"]))
            with self.lock:
                if key not in self.messages:
                    return {"ok": False, "error_code": 400, "description": "Bad Request: message to edit not found"}
                if self.messages[key].get("text") == params.get("text"):
                    return {"ok": False, "error_code": 400, "description": "Bad Request: message is not modified"}
                self.messages[key]["text"] = params.get("text")
            return {"ok": True, "result": True}
        return {"ok": True, "result": True}

    def _poll(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        offset = int(params.get("offset", 0) or 0)
        deadline = time.monotonic() + min(float(params.get("timeout", 0)), 2.0)
        with self.lock:
            self.updates = [u for u in self.updates if u["update_id"] >= offset]
            while not self.updates and time.monotonic() < deadline:
                self.lock.wait(0.05)
            batch = list(self.updates)
            self.delivered += batch
            return batch

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        standin = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                return

            def do_POST(self) -> None:
                prefix = f"/bot{standin.token}/"
                if not self.path.startswith(prefix):
                    self._answer(404, {"ok": False, "error_code": 404, "description": "Not Found"})
                    return
                length = int(self.headers.get("Content-Length") or 0)
                params = _params(self.headers.get("Content-Type") or "", self.rfile.read(length))
                self._answer(200, standin._api(self.path[len(prefix):], params))

            def do_GET(self) -> None:
                prefix, path = f"/file/bot{standin.token}/photos/", urllib.parse.unquote(self.path)
                file_id = path[len(prefix):].removesuffix(".png") if path.startswith(prefix) else ""
                stored = path.removeprefix(f"/file/bot{standin.token}/")
                file_id = next((f for f, p in standin.file_paths.items() if p == stored), file_id)
                data = standin.files.get(file_id)
                if data is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                if standin.download_seconds:
                    threading.Event().wait(standin.download_seconds)
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _answer(self, status: int, body: dict[str, Any]) -> None:
                data = json.dumps(body).encode()
                # Telegram answers an error with its code as the HTTP status too (a client may read either).
                self.send_response(status if body.get("ok", True) else int(body.get("error_code") or 400))
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler


_SENDS = frozenset({"sendMessage", "sendPhoto", "sendVoice", "sendAudio", "sendVideo", "sendDocument",
                    "sendAnimation"})
_TEXT = frozenset({"text", "caption", "callback_data", "data", "description", "emoji", "chat_id", "file_id"})


def _params(content_type: str, body: bytes) -> dict[str, Any]:
    """A Bot API call's parameters as the client sent them: a JSON body, a form (each value JSON-encoded when it is
    not text, as Telegram reads it), or a multipart upload (a file part is kept as `(filename, bytes)`)."""
    if content_type.startswith("application/json"):
        return json.loads(body or b"{}")
    if content_type.startswith("multipart/form-data"):
        message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
            f"Content-Type: {content_type}\r\n\r\n".encode() + body)
        fields: dict[str, Any] = {}
        for part in message.iter_parts():
            name, filename = part.get_param("name", header="content-disposition"), part.get_filename()
            raw = part.get_payload(decode=True) or b""
            fields[str(name)] = (filename, raw) if filename else _value(str(name), raw.decode())
        return fields
    return {key: _value(key, value) for key, value in urllib.parse.parse_qsl(body.decode(), keep_blank_values=True)}


def _value(key: str, text: str) -> Any:
    if key in _TEXT:
        return text
    try:
        return json.loads(text)
    except ValueError:
        return text

"""Google Chat: both adapters against `tests/integration/google_chat_standin.py` (OAuth, the Chat REST API).

Compared: every message Chat holds after the case (its space, thread, body, the reply option, whose token
wrote it, its edits and whether it was deleted), every `media.upload` (whose token, the file part's
content type, a digest of the bytes), and what each side returned. Message and thread names are minted by
the stand-in's counter, the same on both sides' fresh instances, so they are compared as they are.
Inbound: one Chat MESSAGE event with one attachment and no text (with text, `main` types the event TEXT
and the media kind is only its mime), through `main`'s `_prepare_inbound` and `_build_message_event` and
the rewrite's `event_of` and `translate`, then the file as each side downloads it from Chat's media
endpoint with the bot's token.

`main` builds its Chat client with google-api-python-client's `build("chat", "v1")`, which has no
setting for the API's root. Its side rebinds `googleapiclient.discovery.build` in `main`'s process
only, for `chat` only, to the library's own bundled document with its `rootUrl` moved to the stand-in
(the rewrite's `Chat` does the same with its `chat_url`): `client_options.api_endpoint` would move the
API but keep uploads on Google's https root. Both sides run as the same service account (one key the
stand-in knows; its `token_uri` the stand-in) and upload as the user of the shared legacy token file
`main`'s `/setup-files` writes (`google_chat_user_token.json`). `main` runs with HTTP-push inbound (its
Pub/Sub client has no endpoint setting) and the rewrite with the stand-in's Pub/Sub; neither path is
part of a case.

The edit differs on purpose, and the case asserts it (op `edit_markup`): `main`'s `edit_message` patches
the model's Markdown raw while its `send` formats it (the edit came with streaming and tool progress,
44cd79e798; no commit chose raw Markdown, and a streamed final reply is shown by that edit), the rewrite
patches Chat's markup as its `send` does. The rewrite's side checks its stand-in holds the rendered
edit; the edit's text is then compared as "the edit" whichever of the two forms it is.

`main`'s environment lacks google-cloud-pubsub, which its adapter imports with the rest of
the Google stack: `MAIN_SITE` holds it at `main`'s pins (its `uv.lock`), appended after `main`'s own
site-packages so `main`'s pins win (as `main_home.py` does for the SDKs `main`'s venv lacks).
"""

import json
import os
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from tests.integration.google_chat_standin import BOT_TOKEN, SA_EMAIL, SUBSCRIPTION, StandIn, chat_event

from capabilities.harness import DELETE, EDIT, FILES, TYPING, Rig, Step, file, inbound, linked
from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, Outbound, Outcome, PlatformSettings, ReplyTarget
from hermes.gateway.platforms.google_chat import GoogleChatAdapter, create
from hermes.gateway.platforms.google_chat.inbound import Message, event_of, translate
from hermes.gateway.platforms.google_chat.markup import render
from hermes.gateway.types import ids

PLATFORM = "google_chat"
SPACE = "spaces/DM1"
USER_TOKEN, USER_REFRESH = "ya29.ada", "refresh-ada"
RESOURCE = "spaces/DM1/messages/in-1/attachments/a1"
RIG_CHAT = ChatRef(PLATFORM, ids.chat_id(SPACE), ChatType.DM)
MAIN_SITE = Path("/home/dev/workspaces/_refs/tmp/gateway-parity/main-site-google")
MAIN_PINS = ("google-cloud-pubsub==2.43.0", "grpcio==1.84.0", "grpc-google-iam-v1==0.14.5", "grpcio-status==1.84.0",
             "opentelemetry-sdk==1.45.2", "opentelemetry-semantic-conventions==0.66b2")

CASES = {
    "outbound:image": file("image", "photo.png"),
    "outbound:voice": file("voice", "voice.ogg"),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "outbound:animation": linked("dance.gif", "a dance"),
    "edit": Step("edit_markup", EDIT.args),
    "delete": DELETE,
    "typing": TYPING,
    "inbound:image": inbound("image/png", "photo.png"),
    "inbound:audio": inbound("audio/ogg", "voice.ogg"),
    "inbound:video": inbound("video/mp4", "clip.mp4"),
    "inbound:document": inbound("application/pdf", "report.pdf"),
}

MAIN = r'''
import json, os, sys
sys.path.append("/home/dev/workspaces/_refs/tmp/gateway-parity/main-site-google")
import googleapiclient.discovery as discovery
import googleapiclient.discovery_cache as discovery_cache
from gateway.config import PlatformConfig

ROOT = {}
_build = discovery.build


def build(service, version, **kwargs):
    if service != "chat":
        return _build(service, version, **kwargs)
    document = json.loads(discovery_cache.get_static_doc("chat", "v1"))
    document["rootUrl"] = ROOT["url"] + "/"
    kwargs.pop("cache_discovery", None)
    return discovery.build_from_document(document, **kwargs)


discovery.build = build
from plugins.platforms.google_chat.adapter import GoogleChatAdapter


async def make(case):
    ROOT["url"] = case["url"]
    home = os.environ["HERMES_HOME"]
    with open(os.path.join(home, "google_chat_user_token.json"), "w") as out:
        json.dump(case["user_token"] | {"token_uri": case["url"] + "/token"}, out)
    os.chmod(os.path.join(home, "google_chat_user_token.json"), 0o600)
    adapter = GoogleChatAdapter(PlatformConfig(enabled=True, extra={
        "project_id": "hermes-test",
        "service_account_json": json.dumps(case["account"] | {"token_uri": case["url"] + "/token"}),
        "http_events_url": "https://chat.example.com/api/platforms/google_chat/events"}))
    adapter.set_authorization_check(lambda *a, **k: True)
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def custom(adapter, case):
    args = case["step"]["args"]
    sent = await adapter.send(case["chat"], args["text"])
    edited = await adapter.edit_message(case["chat"], sent.message_id, args["edit"])
    return {"ok": sent.success and edited.success}


async def inbound(adapter, case):
    prepared = adapter._prepare_inbound(case["envelope"])
    return await adapter._build_message_event(*prepared)
'''


def _key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def ensure_main_site() -> None:
    """Install `MAIN_PINS` for `main`'s interpreter (the last word of `HERMES_BASELINE`) once."""
    if (MAIN_SITE / "google_cloud_pubsub-2.43.0.dist-info").is_dir():
        return
    python = shlex.split(os.environ["HERMES_BASELINE"])[-1]
    subprocess.run(["uv", "pip", "install", "-q", "--target", str(MAIN_SITE), "--python", python, "--no-deps",
                    *MAIN_PINS], check=True)


class Google(StandIn):
    """The stand-in with one service-account key for both sides, the user's upload token, and a folder
    for the rewrite's home (removed at close)."""

    KEY = _key()

    def __init__(self) -> None:
        ensure_main_site()
        super().__init__()
        self.key = self.KEY
        self.users[USER_REFRESH] = USER_TOKEN
        self._folder = tempfile.TemporaryDirectory(prefix="hermes-capabilities-google-chat-")
        self.folder = Path(self._folder.name)

    def close(self) -> None:
        super().close()
        self._folder.cleanup()


def account(url: str) -> dict[str, Any]:
    """The service account both sides run as (`StandIn.service_account` with the shared key)."""
    pem = Google.KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                   serialization.NoEncryption()).decode()
    return {"type": "service_account", "project_id": "hermes-test", "private_key_id": "k1", "private_key": pem,
            "client_email": SA_EMAIL, "client_id": "1", "token_uri": f"{url}/token"}


def user_token(url: str) -> dict[str, Any]:
    return {"token": USER_TOKEN, "refresh_token": USER_REFRESH, "token_uri": f"{url}/token", "client_id": "cid",
            "client_secret": "csecret", "expiry": "2099-01-01T00:00:00.000000Z", "type": "authorized_user"}


def envelope(step: Step) -> dict[str, Any]:
    name = step.args["name"]
    attachment = {"name": RESOURCE, "contentName": name, "contentType": step.args["mime"],
                  "attachmentDataRef": {"resourceName": RESOURCE}, "source": "UPLOADED_CONTENT"}
    return chat_event(step.args["text"], space=SPACE, name="spaces/DM1/messages/in-1",
                      thread="spaces/DM1/threads/in-1", attachment=[attachment])


def main_extra(step: Step) -> dict[str, Any]:
    extra: dict[str, Any] = {"account": account(""), "user_token": user_token("")}
    if step.op == "inbound":
        extra["envelope"] = envelope(step)
    return extra


def prepare(standin: StandIn, step: Step, files: Path) -> None:
    if step.op == "inbound":
        standin.media[RESOURCE] = FILES[step.args["name"]]


def _who(token: str) -> str:
    return {BOT_TOKEN: "bot", USER_TOKEN: "user"}.get(token, token)


def _edit(step: Step, text: str) -> str:
    if step.op == "edit_markup" and text in (step.args["edit"], render(step.args["edit"])):
        return "the edit"
    return text


def received(standin: StandIn, step: Step) -> dict[str, Any]:
    with standin.lock:
        messages = [{"space": m.space, "thread": m.thread, "body": m.body, "by": _who(m.token),
                     "reply_option": m.reply_option, "edits": [_edit(step, e) for e in m.edits],
                     "deleted": m.deleted}
                    for m in standin.messages]
        uploads = [(_who(token), kind, len(data)) for token, kind, data in standin.uploads]
    return {"messages": messages, "uploads": uploads}


def ours(standin: Google) -> GoogleChatAdapter:
    home = standin.folder / "home"
    home.mkdir(exist_ok=True)
    (home / "google_chat_user_token.json").write_text(json.dumps(user_token(standin.url)))
    (home / "google_chat_user_token.json").chmod(0o600)
    settings = PlatformSettings(PLATFORM, extra={
        "project_id": "hermes-test", "subscription_name": SUBSCRIPTION,
        "service_account_json": json.dumps(account(standin.url)),
        "chat_url": standin.url, "pubsub_url": standin.pubsub_url, "token_url": f"{standin.url}/token"})
    return create(settings, Home.at(home))


async def read_inbound(adapter: Any, standin: StandIn, step: Step) -> tuple[Inbound, bytes]:
    found = event_of(envelope(step), "")
    assert isinstance(found, Message)
    done = translate(found, adapter.counts, 1_796_968_000.0, "case")
    return done.inbound, await adapter.fetch(done.inbound.media[0], 1 << 20)


async def edit_markup(adapter: Any, standin: StandIn, step: Step, files: Path) -> dict[str, Any]:
    target = ReplyTarget(RIG_CHAT)
    sent = await adapter.send(Outbound(target, step.args["text"]))
    assert sent.message_id is not None, sent
    edited = await adapter.edit(sent.message_id, Outbound(target, step.args["edit"]))
    assert [m.edits for m in standin.messages] == [[render(step.args["edit"])]]   # Chat's markup, not Markdown
    return {"ok": sent.outcome is Outcome.OK and edited.outcome is Outcome.OK}


RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=Google, url=lambda s: s.url, main_setup=MAIN, ours=ours,
    chat=RIG_CHAT, received=received, prepare=prepare, ours_inbound=read_inbound, main_extra=main_extra,
    ours_step=edit_markup,
)

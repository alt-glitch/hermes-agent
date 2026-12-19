"""Signal: both adapters against `tests/integration/signal_standin.py` (signal-cli's HTTP daemon).

Compared: every JSON-RPC call the daemon received while the case ran (method and params; the rewrite's
`listAccounts` at connect is left out, a check `main` does not make), and what each side returned. The
RPC request id is minted per call and is not compared.
"""

from pathlib import Path
from typing import Any

from tests.integration.signal_standin import StandIn

from capabilities.harness import FILES, REACT, TYPING, Rig, Step, downloaded, file, inbound, linked, pictures
from hermes.gateway import ChatRef, ChatType, Inbound, PlatformSettings
from hermes.gateway.platforms.signal import SignalAdapter, create
from hermes.gateway.platforms.signal.inbound import translate
from hermes.gateway.types import ids

PLATFORM = "signal"
ACCOUNT = "+15559990000"
ALICE = "+15550001111"
ALICE_UUID = "8f7e6d5c-0000-4000-8000-000000000001"

CASES = {
    "outbound:image": file("image", "photo.png"),
    "linked:image": linked("photo.png", "a photo"),
    "outbound:pictures": pictures(("photo.png", "a chart"), ("dance.gif", ""), "photo.jpg", ("photo.jpg", "a cat")),
    "outbound:voice": file("voice", "voice.ogg"),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "typing": TYPING,
    "reactions": REACT,
    "inbound:image": inbound("image/png", "photo.png", "look at this"),
    "inbound:voice": inbound("audio/ogg", "voice.ogg"),
    "inbound:video": inbound("video/mp4", "clip.mp4"),
    "inbound:document": inbound("application/pdf", "report.pdf", "the report"),
}

MAIN = r'''
from gateway.config import PlatformConfig
from gateway.platforms.base import ProcessingOutcome
from plugins.platforms.signal.adapter import SignalAdapter

ACCOUNT = "+15559990000"


async def make(case):
    adapter = SignalAdapter(PlatformConfig(enabled=True, extra={"http_url": case["url"], "account": ACCOUNT}))
    adapter.set_authorization_check(lambda *a, **k: True)
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def handled(adapter, envelope):
    seen = []

    async def capture(event):
        seen.append(event)
    adapter.handle_message = capture
    await adapter._handle_envelope({"envelope": envelope})
    return seen[0]


async def react(adapter, case):
    event = await handled(adapter, case["envelope"])
    await adapter.on_processing_start(event)
    await adapter.on_processing_complete(event, ProcessingOutcome.SUCCESS)


async def inbound(adapter, case):
    return await handled(adapter, case["envelope"])
'''


def envelope(step: Step | None) -> dict[str, Any]:
    if step is None or step.op != "inbound":
        return StandIn.dm("thanks!", number=ALICE, uuid=ALICE_UUID)
    attachment = {"id": "att-1", "contentType": step.args["mime"], "filename": step.args["name"],
                  "size": len(FILES[step.args["name"]])}
    return StandIn.dm(step.args["text"], number=ALICE, uuid=ALICE_UUID, attachments=[attachment])


def prepare(standin: StandIn, step: Step, files: Path) -> None:
    if step.op == "inbound":
        standin.blobs["att-1"] = FILES[step.args["name"]]


def received(standin: StandIn, step: Step) -> list[dict[str, Any]] | dict[str, Any]:
    calls = [{"method": c["method"], "params": c["params"]} for c in list(standin.calls)
             if c["method"] != "listAccounts"]
    if step.op in ("linked", "pictures"):
        calls = [_alt_kept(c, step) for c in downloaded(calls, step)]
    if step.op != "react":
        return calls
    return {"shown": reactions_shown(calls), "other": [c for c in calls if c["method"] != "sendReaction"]}


def _alt_kept(call: dict[str, Any], step: Step) -> dict[str, Any]:
    """`main` sends a reply's pictures as one batch with one empty body, so the alt texts are dropped; the
    rewrite sends the batch with its alt texts as the message, one per line (REASONS row "a picture a reply
    links"). Asserted: `main`'s empty body on the attachment send reads as the alt texts."""
    params = call["params"]
    alts = [step.args["alt"]] if step.op == "linked" else [i["alt"] for i in step.args["items"] if i["alt"]]
    if call["method"] == "send" and params.get("attachments") and params.get("message") == "":
        return {**call, "params": {**params, "message": "\n".join(alts)}}
    return call


def reactions_shown(calls: list[dict[str, Any]]) -> list[tuple[str, int, str]]:
    """What the user sees on their message after each `sendReaction`: Signal keeps one reaction per
    sender per message, so a new emoji replaces the old one, and `main`'s explicit removal before its
    ✅ (`on_processing_complete`) is a moment with no reaction that the next call ends. Removals are
    shown only when nothing replaces them."""
    shown: list[tuple[str, int, str]] = []
    for index, call in enumerate(calls):
        if call["method"] != "sendReaction":
            continue
        params = call["params"]
        later = any(c["method"] == "sendReaction" for c in calls[index + 1:])
        if params.get("remove") and later:
            continue
        emoji = "" if params.get("remove") else params["emoji"]
        shown.append((params["targetAuthor"], params["targetTimestamp"], emoji))
    return shown


def ours(standin: StandIn) -> SignalAdapter:
    return create(PlatformSettings(PLATFORM, extra={"http_url": standin.url, "account": ACCOUNT}), None)  # ty: ignore[invalid-argument-type]


def _read(adapter: SignalAdapter, step: Step | None) -> Inbound:
    found = translate({"envelope": envelope(step)}, adapter.policy, adapter.memory)
    assert found is not None
    return found


async def seen(adapter: Any, standin: StandIn) -> Inbound:
    return _read(adapter, None)


async def read_inbound(adapter: Any, standin: StandIn, step: Step) -> tuple[Inbound, bytes]:
    found = _read(adapter, step)
    return found, await adapter.fetch(found.media[0], 1 << 20)


RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=lambda: StandIn(ACCOUNT), url=lambda s: s.url, main_setup=MAIN,
    ours=ours, chat=ChatRef(PLATFORM, ids.chat_id(ALICE), ChatType.DM), received=received, prepare=prepare,
    ours_inbound=read_inbound, ours_seen=seen,
    main_extra=lambda step: {"envelope": envelope(step)},
)

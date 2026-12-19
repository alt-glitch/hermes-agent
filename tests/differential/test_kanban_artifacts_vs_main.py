"""Which files a finished card sends after its notice, and how: `hermes.gateway.delivery.artifacts` against `main`'s
own `GatewayKanbanWatchersMixin._deliver_kanban_artifacts` (gateway/kanban_watchers.py) over generated cards.

Each card has staged artifacts, a summary and a result naming files in the pieces that function turns on: paths
that exist and that do not, in inline and fenced code, with trailing punctuation, upper-case extensions, a staged
copy sharing its name with a written scratch original, the same file twice, extensions that are and are not
deliverable. `main` is driven with a recording adapter (its `extract_local_files`, the real one); compared are the
calls it makes: one picture batch, then each video and document, by resolved path.

Skipped unless `HERMES_BASELINE` is set (`tests/differential/baseline.py`).
"""

import os
import random
from pathlib import Path

from baseline import requires_baseline, run_baseline

from hermes.core.home import Home
from hermes.core.media_delivery import Policy
from hermes.gateway.delivery import artifacts

_CODE = r"""
import asyncio, json, sys
from types import SimpleNamespace
from urllib.parse import unquote
from gateway.kanban_watchers import GatewayKanbanWatchersMixin
from gateway.platforms.base import BasePlatformAdapter

class Recorder:
    extract_local_files = staticmethod(BasePlatformAdapter.extract_local_files)
    def __init__(self):
        self.calls = []
    async def send_multiple_images(self, chat_id, images, metadata=None):
        self.calls.append(["pictures", [unquote(url[len("file://"):]) for url, _ in images]])
    async def send_video(self, chat_id, video_path, metadata=None):
        self.calls.append(["video", video_path])
    async def send_document(self, chat_id, file_path, metadata=None):
        self.calls.append(["document", file_path])

async def one(card):
    adapter = Recorder()
    payload = {"summary": card["summary"]}
    if card["artifacts"] is not None:
        payload["artifacts"] = card["artifacts"]
    await GatewayKanbanWatchersMixin._deliver_kanban_artifacts(
        None, adapter=adapter, chat_id="c", metadata={}, event_payload=payload,
        task=SimpleNamespace(result=card["result"]))
    return adapter.calls

print(json.dumps([asyncio.run(one(card)) for card in json.load(sys.stdin)]))
"""

NAMES = ["chart.png", "Photo.JPG", "clip.mp4", "movie.MOV", "report.pdf", "data.csv", "notes.md", "song.mp3",
         "archive.tar.gz", "page.html", "diagram.svg", "anim.gif", "pic.webp", "raw.bin", "scratch.png"]


def _files(root: Path) -> None:
    for name in NAMES:
        (root / name).write_bytes(b"\x89PNG\r\n\x1a\n" if name.endswith(".png") else b"content")
    (root / "staged").mkdir()
    (root / "staged" / "scratch.png").write_bytes(b"\x89PNG\r\n\x1a\n")


def _mention(rng: random.Random, root: Path) -> str:
    name = rng.choice([*NAMES, "missing.png", "gone.pdf"])
    path = f"{root}/{name}"
    match rng.randrange(7):
        case 0:
            return f"`{path}`"
        case 1:
            return f"```\n{path}\n```"
        case 2:
            return f"{path}{rng.choice(['.', ',', ')', '!', ';'])}"
        case 3:
            return f"see {path} and {path}"
        case _:
            return path


def _cards(root: Path, count: int) -> list[dict[str, object]]:
    rng = random.Random(11)
    cards: list[dict[str, object]] = [
        {"artifacts": None, "summary": "", "result": ""},
        {"artifacts": [f"{root}/staged/scratch.png"], "summary": f"made {root}/scratch.png", "result": ""},
        {"artifacts": [f"{root}/chart.png", f"{root}/chart.png", " ", f"{root}/missing.png"], "summary": "",
         "result": f"{root}/clip.mp4 and {root}/report.pdf"},
    ]
    while len(cards) < count:
        staged = [f"{root}/{rng.choice(NAMES)}" for _ in range(rng.randrange(3))]
        if rng.random() < 0.3:
            staged.append(f"{root}/staged/scratch.png")
        prose = [" ".join(_mention(rng, root) for _ in range(rng.randrange(4))) for _ in range(2)]
        cards.append({"artifacts": staged if staged or rng.random() < 0.5 else None, "summary": prose[0],
                      "result": prose[1]})
    return cards


def _ours(card: dict[str, object], home: Home, policy: Policy) -> list[list[object]]:
    staged = card["artifacts"]
    paths = artifacts.chosen([str(a).strip() for a in staged if str(a).strip()] if isinstance(staged, list) else [],
                             str(card["summary"]), str(card["result"]), home, policy)
    pictures = [str(p) for p in paths if p.suffix.lower() in artifacts.PICTURES]
    calls: list[list[object]] = [["pictures", pictures]] if pictures else []
    for path in paths:
        if str(path) not in pictures:
            calls.append(["video" if path.suffix.lower() in artifacts.VIDEOS else "document", str(path)])
    return calls


def _real(calls: list[list[object]]) -> list[object]:
    def real(value: object) -> object:
        return [real(v) for v in value] if isinstance(value, list) else os.path.realpath(str(value))

    return [[kind, real(value)] for kind, value in calls]


@requires_baseline
def test_a_finished_cards_files_as_mains(tmp_path: Path) -> None:
    root = tmp_path / "out"
    root.mkdir()
    _files(root)
    cards = _cards(root, 120)
    theirs = run_baseline(_CODE, cards)
    home = Home.at(tmp_path / "home")
    policy = Policy.parse({}, {"HOME": str(tmp_path / "user")})
    for card, expected in zip(cards, theirs, strict=True):
        assert _real(_ours(card, home, policy)) == _real(expected), card

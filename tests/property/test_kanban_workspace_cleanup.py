"""A card leaving the board (archived, or done) releases its scratch workspace only when nothing else needs it.

`main` learned this one deletion at a time (`hermes_cli/kanban_db*.py`): b8a149cf48 (an `rmtree` only inside the
board's scratch root, by lexical containment, never a path that leaves it), 37e89a7abe (never the scratch root
itself), 222fd55dae (containment checked before anything else), 695d53981f (a directory another live card still
uses stays), 9405cd0812 (a card whose children still work keeps its workspace), 0e21933114 (a parent's workspace
goes only once the parent itself is finished). A symlink is never followed into what it points at.

Here a generated board on a real `kanban.db` holds cards in every state with scratch and directory workspaces that
point at their own folder, a shared one, the scratch root, a folder beside it, a `..` path out of it, a symlink out
of it, or nowhere in particular; each folder on disk holds a marker file. One card is then archived the way the
desktop and the terminal UI drag it (`hermes.kanban.moves.move_task`). What must still exist afterwards follows from
the rules above alone, and one simple case checks that the workspace does go when nothing needs it.
"""

import sqlite3
import tempfile
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.units import epoch_seconds
from hermes.kanban.boards import Boards
from hermes.kanban.moves import MoveRequest, move_task
from hermes.store.kanban import open_board
from hermes.store.kanban_workflow import Directory
from hermes.store.kanban_writes import BoardWriter

# Where a card's workspace points, relative to the board's scratch root `R` (`<home>/kanban/workspaces`).
PLACES = ("own", "unset", "shared", "root", "beside", "dotdot", "symlink", "nested")
LIVE = ("ready", "blocked")
FINISHED = ("archived",)


@dataclass(frozen=True)
class Card:
    place: str
    kind: str          # "scratch" or "dir"
    status: str        # before the move
    parent: int | None  # index of an earlier card


cards = st.lists(
    st.builds(Card, st.sampled_from(PLACES), st.sampled_from(("scratch", "scratch", "dir")),
              st.sampled_from(LIVE + FINISHED), st.none()),
    min_size=1, max_size=6,
).flatmap(lambda cs: st.tuples(
    st.just(cs),
    st.lists(st.one_of(st.none(), st.integers(0, max(0, len(cs) - 1))), min_size=len(cs), max_size=len(cs)),
    st.integers(0, len(cs) - 1),
))


class World:
    def __init__(self, home: Path) -> None:
        self.home = home
        self.boards = Boards.at(home, {})
        self.root = home / "kanban" / "workspaces"
        self.root.mkdir(parents=True)
        self.beside = home / "kanban" / "elsewhere"
        self.beside.mkdir()
        self.shared = self.root / "shared"
        self.markers: dict[Path, Path] = {}

    def folder(self, path: Path) -> Path:
        path.mkdir(parents=True, exist_ok=True)
        marker = path / "keep.txt"
        marker.write_text("work")
        self.markers[path] = marker
        return path

    def path_for(self, place: str, task: str) -> Path | None:
        match place:
            case "own":
                return self.folder(self.root / task)
            case "unset":
                self.folder(self.root / task)
                return None
            case "shared":
                return self.folder(self.shared)
            case "root":
                return self.folder(self.root)
            case "beside":
                return self.folder(self.beside)
            case "dotdot":
                self.folder(self.beside)
                return self.root / ".." / "elsewhere"
            case "symlink":
                link = self.root / f"link-{task}"
                if not link.exists():
                    link.symlink_to(self.folder(self.beside), target_is_directory=True)
                return link
            case "nested":
                return self.folder(self.shared / task)
        raise AssertionError(place)


def _board(world: World, plan: list[Card], parents: list[int | None]) -> list[tuple[str, Card, Path | None]]:
    """The cards, created and moved with the board's own verbs; workspace paths stored as a worker's claim
    (`main`'s dispatcher) stores them."""
    now = epoch_seconds(time.time())
    made: list[tuple[str, Card, Path | None]] = []
    with closing(open_board(world.home / "kanban.db")) as store:
        writer = BoardWriter(store.db)
        for index, card in enumerate(plan):
            parent = parents[index]
            above = [made[parent][0]] if parent is not None and parent < index else []
            if card.kind == "dir":
                task = writer.create(f"card {index}", now, parents=above, workspace=Directory(world.beside))
            else:
                task = writer.create(f"card {index}", now, parents=above)
            path = world.path_for(card.place, task)
            if card.kind == "dir":
                path = path or world.root / task
            made.append((task, card, path))
        with sqlite3.connect(world.home / "kanban.db") as db:
            for task, card, path in made:
                db.execute("UPDATE tasks SET workspace_path = ?, workspace_kind = ? WHERE id = ?",
                           (str(path) if path is not None else None, card.kind, task))
        for task, card, _path in made:
            if card.status == "blocked":
                BoardWriter(store.db).block_by_hand(task, "waiting", None, now)
            elif card.status == "archived":
                BoardWriter(store.db).archive(task, now)
    return made


def _kept(world: World, made: list[tuple[str, Card, Path | None]], parents: list[int | None],
          moved: int) -> set[Path]:
    """Every marker the rules say must survive archiving card *moved*."""
    finished = {i for i, (_t, card, _p) in enumerate(made) if card.status in FINISHED} | {moved}
    children = {i: [j for j, p in enumerate(parents) if p == i and j > i] for i in range(len(made))}
    root = world.root.resolve()
    keep: set[Path] = set()
    for folder in world.markers:
        resolved = folder.resolve()
        if not resolved.is_relative_to(root) or resolved == root:
            keep.add(folder)                    # outside the scratch root, or the root itself (b8a149cf48, 37e89a7abe)
    for i, (task, _card, path) in enumerate(made):
        own = (path or world.root / task).resolve()
        if i not in finished:                   # a live card's workspace, and everything around it (695d53981f)
            keep |= {f for f in world.markers if f.resolve().is_relative_to(own) or own.is_relative_to(f.resolve())}
        if any(j not in finished for j in children[i]):   # children still working (9405cd0812, 0e21933114)
            keep |= {f for f in world.markers if f.resolve() == own}
    return keep


@settings(max_examples=150, deadline=None)
@given(cards)
# Found by a shuffled run (tmp/proofs/runs-mp1/shuf-kanban-1): archiving a card whose workspace is a folder that
# holds an archived parent's workspace, while that parent's child still works, removed the parent's folder too.
@example(case=([Card("own", "scratch", "ready", None), Card("nested", "scratch", "archived", None),
                Card("own", "scratch", "ready", None), Card("shared", "scratch", "ready", None)],
               [None, None, 1, None], 3))
def test_archiving_a_card_never_removes_a_workspace_something_still_needs(case) -> None:  # type: ignore[no-untyped-def]
    plan, parents, moved = case
    with tempfile.TemporaryDirectory() as tmp:
        world = World(Path(tmp))
        made = _board(world, plan, parents)
        task, card, _path = made[moved]
        if card.status == "archived":
            return
        move_task(world.boards, MoveRequest(board=None, task=task, status="archived"))
        for folder in _kept(world, made, parents, moved):
            assert world.markers[folder].is_file(), (folder, plan, parents, moved)
        assert world.root.is_dir() and world.beside.is_dir()


def test_an_archived_cards_own_scratch_folder_is_released() -> None:
    """The positive half: a card with its own scratch folder and nothing else on the board goes away whole."""
    with tempfile.TemporaryDirectory() as tmp:
        world = World(Path(tmp))
        made = _board(world, [Card("own", "scratch", "ready", None), Card("own", "scratch", "ready", None)],
                      [None, None])
        (task, _card, path), (_other, _c, other_path) = made
        assert path is not None and other_path is not None
        move_task(world.boards, MoveRequest(board=None, task=task, status="archived"))
        assert not path.exists()
        assert (other_path / "keep.txt").is_file()

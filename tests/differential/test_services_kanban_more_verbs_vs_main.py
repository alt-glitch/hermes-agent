"""The kanban verbs added after the first differential (boards create/rm, tail, watch, context, notify-*, the review
lifecycle, attachments, gc, repair, boards export/import, swarm), against `main` on the same board: `main` builds a
board, each side gets a copy, every step runs on both, and stdout, stderr and the exit code must be equal (ids a
step mints, stored times and the home's path masked); at the end the boards (tasks, links, comments, events with
their payloads, runs, attachments, subscriptions) and the board directories must be equal. The verbs: `hermes
kanban boards create`, `hermes kanban boards rm`, `hermes kanban boards list`, `hermes kanban boards export`,
`hermes kanban boards import`, `hermes kanban tail`, `hermes kanban watch`, `hermes kanban context`, `hermes kanban
notify-subscribe`, `hermes kanban notify-list`, `hermes kanban notify-unsubscribe`, `hermes kanban request-review`,
`hermes kanban request-changes`, `hermes kanban reopen-review`, `hermes kanban attach`, `hermes kanban
attachments`, `hermes kanban attach-rm`, `hermes kanban gc`, `hermes kanban repair`, `hermes kanban swarm`.

`tail` and `watch` run until Ctrl-C: each side is started, given the same writes, then interrupted (SIGINT).
Needs `HERMES_MAIN`.
"""

import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main
from test_services_kanban_verbs_vs_main import ID, NEW, _board, _clean, _run

pytestmark = requires_main

ARCHIVED = re.compile(r"(_archived/[a-z0-9_-]+)-\d{9,}")
AGE = re.compile(r", (just now|\d+[mhd] ago)")
ELAPSED = re.compile(r"(?<=\s)\d+(?:\.\d)?[smh](?=\s+TIME)")


def _command(side: str, home: Path, argv: list[str]) -> tuple[list[str], dict[str, str]]:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "HERMES_PROFILE": "judge"}
    if side == "main":
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(home.parent))
        return [str(launcher()), str(main_hermes()), *argv], env
    env.update(HERMES_HOME=str(home))
    return [str(NEW), *argv], env


def _stream(side: str, home: Path, argv: list[str], writes: list[list[str]]) -> tuple[int, str, str]:
    """Start a following command, wait for its header, run `writes` on the same home, let it print, then Ctrl-C."""
    command, env = _command(side, home, argv)
    out_path, err_path = home.parent / f"{side}-stream.out", home.parent / f"{side}-stream.err"
    with out_path.open("w") as out, err_path.open("w") as err:
        process = subprocess.Popen(command, stdout=out, stderr=err, env=env, stdin=subprocess.DEVNULL)
        deadline = time.monotonic() + 60
        while "Ctrl-C" not in out_path.read_text() and time.monotonic() < deadline and process.poll() is None:
            time.sleep(0.1)
        for write in [*writes, None]:
            if write is not None:
                _run(side, home, write)
            size, still = -1, 0.0
            while still < 1.5 and time.monotonic() < deadline:  # each write seen before the next: quiet for 1.5 s
                time.sleep(0.1)
                now = out_path.stat().st_size
                still = still + 0.1 if now == size else 0.0
                size = now
        process.send_signal(signal.SIGINT)
        code = process.wait(timeout=30)
    return code, out_path.read_text(), err_path.read_text()


def _directories(home: Path) -> dict[str, object]:
    """Every `board.json` (creation time dropped), the archived boards' names, the current-board pointer."""
    root = home / "kanban"
    boards = {}
    for path in sorted(root.glob("boards/**/board.json")):
        meta = json.loads(path.read_text())
        meta.pop("created_at", None)
        boards[ARCHIVED.sub(r"\1-T", str(path.relative_to(root)))] = meta
    files = sorted(
        ARCHIVED.sub(r"\1-T", str(p.relative_to(root)))
        for p in root.glob("**/*")
        if p.is_file()
        and not p.name.startswith("kanban.db-")
        and not p.name.endswith(".lock")
        and ".corrupt." not in p.name
    )
    current = (root / "current").read_text() if (root / "current").exists() else None
    return {"boards": boards, "files": files, "current": current}


def _extra(home: Path) -> dict[str, object]:
    conn = sqlite3.connect(f"file:{home / 'kanban.db'}?mode=ro", uri=True)
    title = {r[0]: r[1] for r in conn.execute("SELECT id, title FROM tasks")}
    found = {
        "attachments": sorted(
            (title.get(r[0], r[0]), r[1], r[2], r[3], r[4], str(r[5]).replace(str(home), "HOME"))
            for r in conn.execute(
                "SELECT task_id, filename, content_type, size, uploaded_by, stored_path FROM task_attachments"
            )
        ),
        "subscriptions": sorted(
            (title.get(r[0], r[0]), *r[1:])
            for r in conn.execute(
                "SELECT task_id, platform, chat_id, thread_id, user_id, user_id_alt, chat_type, notifier_profile,"
                " delivery_mode, delivery_metadata, last_event_id FROM kanban_notify_subs"
            )
        ),
        "assignees": sorted((r[0], r[1]) for r in conn.execute("SELECT title, assignee FROM tasks")),
    }
    conn.close()
    return found


def _with(side: str, home: Path, argv: list[str], extra: dict[str, str]) -> tuple[int, str, str]:
    command, env = _command(side, home, argv)
    done = subprocess.run(
        command, capture_output=True, text=True, env={**env, **extra}, stdin=subprocess.DEVNULL, timeout=120
    )
    return done.returncode, done.stdout, done.stderr


def _placed(arg: str, homes: dict[str, Path], side: str) -> str:
    """`{HOME}` is the side's own home, `{OTHER}` the other side's (an archive one build made, read by the other)."""
    other = homes["new" if side == "main" else "main"]
    return arg.replace("{HOME}", str(homes[side])).replace("{OTHER}", str(other))


def _compare(
    homes: dict[str, Path], steps: list[list[str]], known: set[str], extra: dict[str, str] | None = None
) -> list[object]:
    differences: list[object] = []
    for argv in steps:
        got = {
            side: _with(side, home, [_placed(a, homes, side) for a in argv], extra or {})
            for side, home in homes.items()
        }
        cleaned = {
            side: (rc, _mask(_clean(out, homes[side], known)), _mask(_clean(err, homes[side], known)))
            for side, (rc, out, err) in got.items()
        }
        if cleaned["main"] != cleaned["new"]:
            differences.append((argv, cleaned["main"], cleaned["new"]))
    return differences


CORRUPT = re.compile(r"\.corrupt\.[0-9a-f]{16}\.bak")
SIZE = re.compile(r'(Size: +[\d.]+ [KMGT]?B|"size": \d+)')


def _mask(text: str) -> str:
    text = SIZE.sub("SIZE", CORRUPT.sub(".corrupt.HASH.bak", text))
    return ELAPSED.sub("ELAPSED", AGE.sub(", AGE", ARCHIVED.sub(r"\1-T", text)))


def _base(
    tmp_path: Path, creates: list[tuple[str, list[str]]], prepare: Callable[[Path, dict[str, str]], None] | None = None
) -> tuple[dict[str, Path], dict[str, str]]:
    base = tmp_path / "base"
    base.mkdir()
    ids: dict[str, str] = {}
    for key, argv in creates:
        rc, out, err = _run("main", base, ["kanban", *[ids.get(a, a) for a in argv]])
        assert rc == 0, err
        ids[key] = ID.findall(out)[0]
    if prepare is not None:
        prepare(base, ids)
    homes = {side: tmp_path / side / "home" for side in ("main", "new")}
    for home in homes.values():
        shutil.copytree(base, home)
    return homes, ids


def _titled(home: Path, text: str) -> str:
    """Task ids inside text (a comment body, a path) replaced by their task's title: each side mints its own ids."""
    conn = sqlite3.connect(f"file:{home / 'kanban.db'}?mode=ro", uri=True)
    titles = {r[0]: r[1] for r in conn.execute("SELECT id, title FROM tasks")}
    conn.close()
    return ID.sub(lambda m: f"<{titles.get(m[0], m[0])}>", text.replace(str(home), "HOME"))


def _named_board(home: Path) -> str:
    """The board with ids named, its unordered parts sorted after naming: a body that quotes another task's id
    sorts by that task's title, not by an id each side minted at random."""
    board = json.loads(_titled(home, json.dumps(_board(home), sort_keys=True)))
    for part in ("tasks", "links", "comments"):
        board[part] = sorted(board[part], key=lambda row: json.dumps(row, sort_keys=True))
    return json.dumps(board, sort_keys=True)


def _same_boards(homes: dict[str, Path]) -> None:
    boards = {side: _named_board(home) for side, home in homes.items()}
    assert boards["main"] == boards["new"]
    assert _extra(homes["main"]) == _extra(homes["new"])
    assert _directories(homes["main"]) == _directories(homes["new"])


def test_boards_streams_context(tmp_path: Path) -> None:
    homes, ids = _base(
        tmp_path,
        [
            ("P", ["create", "parent", "--assignee", "w1", "--body", "opening post"]),
            ("C", ["create", "child", "--parent", "P", "--assignee", "w2", "--max-runtime", "10m"]),
            ("S", ["create", "solo", "--tenant", "acme", "--workspace", "dir:/tmp/somewhere"]),
        ],
    )
    p, c, s = ids["P"], ids["C"], ids["S"]
    k = ["kanban"]
    steps = [
        [*k, "comment", c, "please", "look"],
        [*k, "complete", p, "--result", "done it", "--summary", "the summary", "--metadata", '{"files": 2}'],
        [*k, "context", c],
        [*k, "context", p],
        [*k, "context", s],
        [*k, "context", "t_00000000"],
        [*k, "boards", "create", "alpha", "--name", "Alpha Board", "--description", "d", "--icon", "A"],
        [*k, "boards", "create", "alpha"],
        [*k, "boards", "create", "Bad Slug"],
        [*k, "boards", "create", "beta-two", "--switch", "--default-workdir", "/tmp/w"],
        [*k, "boards", "list"],
        [*k, "list"],
        [*k, "--board", "alpha", "create", "on alpha"],
        [*k, "--board", "alpha", "list"],
        [*k, "boards", "rm", "default"],
        [*k, "boards", "rm", "nope"],
        [*k, "boards", "rm", "beta-two"],
        [*k, "boards", "show"],
        [*k, "boards", "list", "--all"],
        [*k, "boards", "rm", "alpha", "--delete"],
        [*k, "boards", "create", "beta-two"],
        [*k, "boards", "delete", "beta-two"],
        [*k, "boards", "list", "--all"],
        [*k, "boards", "create", "default", "--name", "Home"],
    ]
    differences = _compare(homes, steps, set(ids.values()))
    for argv, writes in (
        ([*k, "tail", c, "--interval", "0.2"], [[*k, "comment", c, "during tail"]]),
        ([*k, "tail", "t_00000000", "--interval", "0.2"], []),
        ([*k, "watch", "--interval", "0.2"], [[*k, "comment", s, "seen"], [*k, "assign", s, "w3"]]),
        ([*k, "watch", "--interval", "0.2", "--kinds", "assigned"], [[*k, "comment", s, "x"], [*k, "assign", s, "w4"]]),
        ([*k, "watch", "--interval", "0.2", "--assignee", "w4"], [[*k, "comment", s, "y"], [*k, "comment", c, "z"]]),
    ):
        got = {side: _stream(side, home, argv, writes) for side, home in homes.items()}
        cleaned = {
            side: (rc, _clean(out, homes[side], set(ids.values())), _clean(err, homes[side], set(ids.values())))
            for side, (rc, out, err) in got.items()
        }
        if cleaned["main"] != cleaned["new"]:
            differences.append((argv, cleaned["main"], cleaned["new"]))
    assert not differences, json.dumps(differences, indent=1, ensure_ascii=False)[:8000]
    _same_boards(homes)
    assert os.path.exists(homes["new"] / "kanban.db")


def test_notify(tmp_path: Path) -> None:
    homes, ids = _base(tmp_path, [("C", ["create", "child", "--assignee", "w2"]), ("S", ["create", "solo"])])
    c, s = ids["C"], ids["S"]
    k, sub = ["kanban"], ["kanban", "notify-subscribe"]
    steps = [
        [*sub, c, "--platform", "telegram", "--chat-id", "42"],
        [*sub, c, "--platform", "telegram", "--chat-id", "42", "--thread-id", "7", "--delivery-mode", "wake"],
        [*sub, c, "--platform", "telegram", "--chat-id", "42", "--chat-type", "group", "--guild-id", "g1"],
        [*sub, s, "--platform", "telegram", "--chat-id", "42", "--thread-id", "9"],
        [*sub, s, "--platform", "telegram", "--chat-id", "42", "--thread-id", "8"],
        [*sub, s, "--platform", "Telegram", "--chat-id", "42"],
        [*sub, c, "--platform", "slack", "--chat-id", "C1", "--user-id", "u1", "--notifier-profile", "ops"],
        [*sub, c, "--platform", "slack", "--chat-id", "C1", "--user-id-alt", "alt", "--parent-chat-id", "p1"],
        [*sub, c, "--platform", "api_server", "--chat-id", "a"],
        [*sub, "t_00000000", "--platform", "x", "--chat-id", "y"],
        [*k, "comment", c, "later"],
        [*sub, c, "--platform", "discord", "--chat-id", "d", "--delivery-mode", "notify+wake"],
        [*k, "notify-list"],
        [*k, "notify-list", c],
        [*k, "notify-list", "--json"],
        [*k, "notify-list", "t_00000000"],
        [*k, "notify-unsubscribe", c, "--platform", "telegram", "--chat-id", "42"],
        [*k, "notify-unsubscribe", c, "--platform", "telegram", "--chat-id", "42"],
        [*k, "notify-unsubscribe", c, "--platform", "telegram", "--chat-id", "42"],
        [*k, "notify-unsubscribe", s, "--platform", "telegram", "--chat-id", "42"],
        [*k, "notify-unsubscribe", s, "--platform", "telegram", "--chat-id", "42", "--thread-id", "8"],
        [*k, "notify-unsubscribe", s, "--platform", "telegram", "--chat-id", "42"],
        [*k, "notify-list"],
    ]
    differences = _compare(homes, steps, set(ids.values()))
    session = {
        "HERMES_SESSION_PLATFORM": "telegram",
        "HERMES_SESSION_CHAT_ID": "77",
        "HERMES_SESSION_THREAD_ID": "5",
        "HERMES_SESSION_USER_ID": "me",
        "HERMES_SESSION_USER_ID_ALT": "me2",
    }
    session_steps = [
        [*sub, c, "--platform", "telegram", "--chat-id", "77"],
        [*sub, c, "--platform", "telegram", "--chat-id", "77", "--thread-id", "6"],
        [*sub, s, "--platform", "telegram", "--chat-id", "78"],
        [*k, "notify-list", "--json"],
        [*k, "notify-unsubscribe", c, "--platform", "telegram", "--chat-id", "77"],
        [*k, "notify-list"],
    ]
    differences += _compare(homes, session_steps, set(ids.values()), session)
    assert not differences, json.dumps(differences, indent=1, ensure_ascii=False)[:8000]
    _same_boards(homes)


def _main_python(home: Path, code: str) -> None:
    """Run `code` in `main`'s interpreter against `home` (a state the CLI cannot reach, such as a review claim)."""
    python = main_hermes().with_name("python")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home.parent / "user"), "TZ": "UTC", "BENCH_HOME": str(home)}
    env["BENCH_CWD"] = str(home.parent)
    done = subprocess.run([str(launcher()), str(python), "-c", code], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr


def test_review_lifecycle(tmp_path: Path) -> None:
    creates = [
        ("P", ["create", "open parent"]),
        ("A", ["create", "impl", "--assignee", "w1"]),
        ("B", ["create", "self review", "--assignee", "rev1"]),
        ("D", ["create", "waits", "--parent", "P"]),
        ("E", ["create", "under review", "--assignee", "w1"]),
        ("F", ["create", "waiting review", "--assignee", "w3"]),
        ("G", ["create", "secret"]),
        ("H", ["create", "plain"]),
    ]
    k = ["kanban"]

    def prepare(base: Path, ids: dict[str, str]) -> None:
        a, e, f = ids["A"], ids["E"], ids["F"]
        for argv in (
            [*k, "claim", a],
            [*k, "claim", e],
            [*k, "request-review", e, "--reviewer", "rev2", "--summary", "first pass"],
            [*k, "request-review", f, "--reviewer", "r3"],
        ):
            assert _run("main", base, argv)[0] == 0
        _main_python(
            base,
            "from hermes_cli import kanban_db as kb, kanban_db_connect as kbc\n"
            f"with kbc.connect_closing() as conn: assert kb.claim_review_task(conn, {e!r})",
        )

    homes, ids = _base(tmp_path, creates, prepare)
    a, b, d, e, f, g, h = (ids[x] for x in "ABDEFGH")
    steps = [
        [
            *k,
            "request-review",
            a,
            "--summary",
            "did it",
            "--reviewer",
            "Rev1",
            "--metadata",
            '{"artifacts": ["/tmp/a"]}',
        ],
        [*k, "request-review", a],
        [*k, "request-review", "t_00000000"],
        [*k, "request-review", d],
        [*k, "request-review", b],
        [*k, "request-review", h, "--metadata", "[1]"],
        [*k, "request-review", h, "--metadata", "{bad"],
        [*k, "request-changes", e, "fix", "this"],
        [*k, "request-changes", e, "again"],
        [*k, "request-changes", a, "x"],
        [*k, "request-changes", "t_00000000", "x"],
        [*k, "request-changes", e, " "],
        [*k, "reopen-review", f, "--reason", "needs tests"],
        [*k, "reopen-review", f],
        [*k, "reopen-review", a, "t_00000000"],
        [*k, "request-review", e, "--summary", "second pass"],
        [*k, "request-review", g, "--summary", "key ghp_abcdefghijklmnopqrstuvwxyz0123456789AB done"],
        [*k, "request-review", h, "--summary", "  "],
        [*k, "runs", e],
        [*k, "show", e],
        [*k, "list"],
    ]
    differences = _compare(homes, steps, set(ids.values()))
    differences += _compare(homes, [[*k, "request-review", b]], set(ids.values()), {"HERMES_KANBAN_TASK": h})
    assert not differences, json.dumps(differences, indent=1, ensure_ascii=False)[:8000]
    _same_boards(homes)


def test_attachments(tmp_path: Path) -> None:
    files = tmp_path / "files"
    files.mkdir()
    (files / "note.txt").write_text("hello attachments\n")
    (files / "data.bin").write_bytes(bytes(range(256)) * 9)
    homes, ids = _base(tmp_path, [("A", ["create", "with files", "--assignee", "w1"]), ("B", ["create", "bare"])])
    a, b = ids["A"], ids["B"]
    note, data = str(files / "note.txt"), str(files / "data.bin")
    k = ["kanban"]
    steps = [
        [*k, "attach", a, note],
        [*k, "attach", a, note],
        [*k, "attach", a, data, "--name", "../sub/x.md", "--content-type", "text/plain", "--author", "bob"],
        [*k, "attach", a, data],
        [*k, "attach", "t_00000000", note],
        [*k, "attach", a, str(files / "missing.txt")],
        [*k, "attach", a, note, "--name", "..."],
        [*k, "attachments", a],
        [*k, "attachments", a, "--json"],
        [*k, "attachments", b],
        [*k, "attachments", "t_00000000"],
        [*k, "context", a],
        [*k, "attach-rm", "2"],
        [*k, "attach-rm", "2"],
        [*k, "attach-rm", "999"],
        [*k, "attachments", a],
        [*k, "show", a],
    ]
    differences = _compare(homes, steps, set(ids.values()))
    differences += _compare(homes, [[*k, "attach", a, note]], set(ids.values()), {"HERMES_KANBAN_TASK": b})
    assert not differences, json.dumps(differences, indent=1, ensure_ascii=False)[:8000]
    _same_boards(homes)


def test_gc_and_repair(tmp_path: Path) -> None:
    creates = [
        ("A", ["create", "archived scratch"]),
        ("B", ["create", "archived claimed"]),
        ("C", ["create", "live"]),
        ("D", ["create", "archived dir", "--workspace", f"dir:{tmp_path / 'outside'}"]),
        ("E", ["create", "done"]),
    ]
    k = ["kanban"]

    def prepare(base: Path, ids: dict[str, str]) -> None:
        a, b, d, e = ids["A"], ids["B"], ids["D"], ids["E"]
        for argv in ([*k, "claim", b], [*k, "complete", e, "--result", "r"], [*k, "archive", a, b, d]):
            assert _run("main", base, argv)[0] == 0
        for task in (a, b, ids["C"]):
            (base / "kanban" / "workspaces" / task).mkdir(parents=True, exist_ok=True)
            (base / "kanban" / "workspaces" / task / "f").write_text("x")
        (tmp_path / "outside").mkdir()
        logs = base / "kanban" / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        for name, age in (("old.log", 40), ("new.log", 1)):
            (logs / name).write_text(name)
            stamp = time.time() - age * 86400
            os.utime(logs / name, (stamp, stamp))
        conn = sqlite3.connect(base / "kanban.db")
        conn.execute("UPDATE task_events SET created_at = created_at - 40 * 86400 WHERE task_id IN (?, ?)", (a, e))
        conn.execute("INSERT INTO task_events (task_id, kind, created_at) VALUES (?, 'decomposed', 1)", (a,))
        conn.commit()
        conn.close()
        assert _run("main", base, [*k, "boards", "create", "bad"])[0] == 0
        (base / "kanban" / "boards" / "bad" / "kanban.db").write_bytes(b"not a database at all" * 100)
        assert _run("main", base, [*k, "boards", "create", "idx"])[0] == 0
        conn = sqlite3.connect(base / "kanban" / "boards" / "idx" / "kanban.db")
        conn.execute("INSERT INTO tasks (id, title, status, created_at) VALUES ('t_0000abcd', 'z', 'ready', 1)")
        conn.execute("PRAGMA writable_schema = ON")
        conn.execute(
            "UPDATE sqlite_master SET sql = replace(sql, 'tasks(status)', 'tasks(title)')"
            " WHERE name = 'idx_tasks_status'"
        )
        conn.commit()
        conn.close()

    homes, ids = _base(tmp_path, creates, prepare)
    steps = [
        [*k, "gc", "--event-retention-days", "-1"],
        [*k, "gc", "--event-retention-days", "0", "--log-retention-days", "0"],
        [*k, "gc"],
        [*k, "gc"],
        [*k, "show", ids["A"]],
        [*k, "repair"],
        [*k, "repair", "--json"],
        [*k, "--board", "nope", "repair"],
        [*k, "--board", "bad", "repair"],
        [*k, "--board", "bad", "repair", "--json"],
        [*k, "--board", "idx", "repair", "--json"],
        [*k, "--board", "idx", "repair"],
        [*k, "boards", "rm", "bad", "--delete"],
        [*k, "gc"],
        [*k, "show", ids["B"]],
    ]
    differences = _compare(homes, steps, set(ids.values()))
    assert not differences, json.dumps(differences, indent=1, ensure_ascii=False)[:8000]
    _same_boards(homes)
    for home in homes.values():
        # B's stored path is the building home's (outside this home's managed roots): kept, as `main` keeps it
        assert sorted(p.name for p in (home / "kanban" / "workspaces").iterdir()) == sorted([ids["B"], ids["C"]])
        assert sorted(p.name for p in (home / "kanban" / "logs").iterdir()) == ["new.log"]


def _archive(path: Path) -> dict[str, object]:
    import tarfile

    with tarfile.open(path, "r:gz") as tar:
        names = sorted(m.name for m in tar.getmembers())
        root = names[0].split("/")[0]
        manifest = json.load(tar.extractfile(f"{root}/manifest.json"))  # type: ignore[arg-type]
        meta = json.load(tar.extractfile(f"{root}/board.json"))  # type: ignore[arg-type]
    for key in ("exported_at", "hermes_version"):
        manifest.pop(key)
    meta.pop("created_at", None)
    return {"names": names, "manifest": manifest, "board": meta}


def test_export_import(tmp_path: Path) -> None:
    files = tmp_path / "files"
    files.mkdir()
    (files / "spec.md").write_text("# spec\n")
    creates = [
        ("A", ["create", "with file", "--assignee", "w1", "--body", "b"]),
        ("B", ["create", "running", "--assignee", "w2"]),
        ("C", ["create", "dir task", "--workspace", f"dir:{tmp_path}"]),
        ("D", ["create", "child", "--parent", "A"]),
    ]
    k = ["kanban"]

    def prepare(base: Path, ids: dict[str, str]) -> None:
        a, b = ids["A"], ids["B"]
        for argv in (
            [*k, "attach", a, str(files / "spec.md")],
            [*k, "comment", a, "a note"],
            [*k, "claim", b],
            [*k, "notify-subscribe", a, "--platform", "slack", "--chat-id", "C9"],
            [*k, "boards", "rename", "default", "Home Board"],
            [*k, "boards", "set-default-workdir", "default", "/tmp/wd"],
        ):
            assert _run("main", base, argv)[0] == 0
        (base / "kanban" / "logs").mkdir(parents=True, exist_ok=True)
        (base / "kanban" / "logs" / f"{b}.log").write_text("worked\n")

    homes, ids = _base(tmp_path, creates, prepare)
    steps = [
        [*k, "boards", "export", "-o", "{HOME}/out/default.tar.gz"],
        [*k, "boards", "export", "--json", "-o", "{HOME}/out/lean", "--no-attachments", "--include-logs"],
        [*k, "boards", "export", "nope"],
        [*k, "boards", "import", "{HOME}/out/default.tar.gz"],
        [*k, "boards", "import", "{HOME}/out/default.tar.gz", "--as", "Copy", "--switch"],
        [*k, "boards", "import", "{HOME}/out/lean.tar.gz"],
        [*k, "boards", "import", "{HOME}/out/missing.tar.gz"],
        [*k, "boards", "import", "{HOME}/out/default.tar.gz", "--as", "Bad Slug"],
        [*k, "boards", "import", "{OTHER}/out/default.tar.gz", "--as", "crossed"],
        [*k, "boards", "list"],
        [*k, "boards", "show"],
        [*k, "--board", "default-2", "list"],
        [*k, "--board", "default-2", "show", ids["A"]],
        [*k, "--board", "default-2", "attachments", ids["A"]],
        [*k, "--board", "default-3", "attachments", ids["A"]],
        [*k, "--board", "crossed", "show", ids["B"]],
        [*k, "--board", "copy", "boards", "export", "--json", "-o", "{HOME}/out/copy.tgz"],
        [*k, "boards", "export", "copy", "-o", "{HOME}/out/copy"],
        [*k, "boards", "import", "{HOME}/out/copy.tar.gz"],
    ]
    differences = _compare(homes, steps, set(ids.values()))
    assert not differences, json.dumps(differences, indent=1, ensure_ascii=False)[:8000]
    _same_boards(homes)
    for slug in ("default-2", "default-3", "copy", "crossed", "copy-2"):
        boards = {
            side: json.dumps(_board(home / "kanban" / "boards" / slug), sort_keys=True).replace(str(home), "HOME")
            for side, home in homes.items()
        }
        assert boards["main"] == boards["new"], slug
    for name in ("default.tar.gz", "lean.tar.gz", "copy.tar.gz"):
        assert _archive(homes["main"] / "out" / name) == _archive(homes["new"] / "out" / name), name


def test_swarm(tmp_path: Path) -> None:
    homes, ids = _base(tmp_path, [("A", ["create", "existing", "--idempotency-key", "plain"])])
    k = ["kanban", "swarm"]
    steps = [
        [
            *k,
            "ship the thing",
            "--worker",
            "Res:research it:web,notes",
            "--worker",
            "w2:build it",
            "--verifier",
            "Rev",
            "--synthesizer",
            "syn",
            "--tenant",
            "acme",
            "--priority",
            "3",
            "--idempotency-key",
            "s1",
        ],
        [
            *k,
            "ship the thing",
            "--worker",
            "res:again",
            "--verifier",
            "rev",
            "--synthesizer",
            "syn",
            "--idempotency-key",
            "s1",
            "--json",
        ],
        [
            *k,
            "second\nline two",
            "--worker",
            "a:one",
            "--worker",
            "b:two",
            "--worker",
            "c:three",
            "--verifier",
            "v",
            "--synthesizer",
            "s",
            "--created-by",
            "Boss",
            "--json",
        ],
        [
            *k,
            "under existing",
            "--worker",
            "a:one",
            "--verifier",
            "v",
            "--synthesizer",
            "s",
            "--idempotency-key",
            "plain",
        ],
        [*k, "no workers", "--verifier", "v", "--synthesizer", "s"],
        [*k, "bad worker", "--worker", "justone", "--verifier", "v", "--synthesizer", "s"],
        [*k, "  ", "--worker", "a:b", "--verifier", "v", "--synthesizer", "s"],
        [*k, "blank verifier", "--worker", "a:b", "--verifier", " ", "--synthesizer", "s"],
        [*k, "blank title", "--worker", "a: ", "--verifier", "v", "--synthesizer", "s"],
        ["kanban", "list"],
    ]
    differences = _compare(homes, steps, set(ids.values()))
    assert not differences, json.dumps(differences, indent=1, ensure_ascii=False)[:8000]
    _same_boards(homes)

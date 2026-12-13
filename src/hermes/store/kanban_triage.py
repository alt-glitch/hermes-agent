"""Apply an operator or auxiliary model's reviewed triage plan in one board transaction."""

from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import assert_never

from hermes.core.ids import TaskId, new_task_id, task_id
from hermes.core.units import EpochSeconds
from hermes.store.kanban import KanbanStore, Task, TaskStatus
from hermes.store.kanban_notifications import inherit
from hermes.store.kanban_workflow import Move
from hermes.store.kanban_writes import BoardWriter, KanbanRefused, _settle, _Tx


@dataclass(frozen=True)
class Child:
    title: str
    body: str
    assignee: str
    parents: tuple[int, ...]


@dataclass(frozen=True)
class Specify:
    """Rewrite the task itself; a field left None (or "") keeps what the task has."""

    title: str | None
    body: str | None
    assignee: str = ""


@dataclass(frozen=True)
class Decompose:
    """Split the task into *children*; the root waits on them under *assignee*."""

    assignee: str
    children: tuple[Child, ...]
    promote: bool = True


type Plan = Specify | Decompose


def _note(tx: _Tx, task: TaskId, actor: str, text: str) -> None:
    tx.conn.execute("INSERT INTO task_comments(task_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                    (task, actor, text, tx.now))


def _specify(tx: _Tx, root: TaskId, plan: Specify, author: str) -> None:
    existing = tx.row(root)
    fields = {"title": plan.title, "body": plan.body, "assignee": plan.assignee}
    updates = {k: v for k, v in fields.items() if v and v != existing[k]}
    assignments = "".join(f", {key}=?" for key in updates)
    tx.move(root, Move.MANUAL, TaskStatus.TODO, sets=assignments, args=tuple(updates.values()))
    if updates and author:
        _note(tx, root, author, "Specified — updated " + ", ".join(updates) + " and promoted to todo.")
    tx.event(root, "specified", {"changed_fields": list(updates)} if updates else None)
    _settle(tx, root)


def _expand(tx: _Tx, root: TaskId, plan: Decompose, author: str) -> list[TaskId]:
    task = tx.row(root)
    if tx.conn.execute("SELECT 1 FROM task_events WHERE kind='decomposed' AND task_id=?", (root,)).fetchone():
        raise KanbanRefused("task already decomposed or moved out of triage")
    kind = task["workspace_kind"] or "scratch"
    path = task["workspace_path"]
    if kind == "worktree" and path:
        # A project reserves <repo>/.worktrees/<root> on creation. Give siblings their own
        # checkout from the repository anchor even when no board default is set.
        parent = Path(path).parent
        if parent.name == ".worktrees":
            path = str(parent.parent)
    ids = [new_task_id() for _ in plan.children]
    for key, spec in zip(ids, plan.children, strict=True):
        tx.conn.execute(
            "INSERT INTO tasks(id,title,body,assignee,status,workspace_kind,workspace_path,"
            "tenant,created_at,created_by)"
            " VALUES(?,?,?,?,'todo',?,?,?,?,?)",
            (key, spec.title, spec.body, spec.assignee, kind, path, task["tenant"], tx.now, author),
        )
        tx.event(key, "created", {"by": author, "from_decompose_of": root})
        inherit(tx.conn, key, (root,), tx.now)
    for key, spec in zip(ids, plan.children, strict=True):
        for index in dict.fromkeys(spec.parents):
            tx.conn.execute("INSERT INTO task_links(parent_id,child_id) VALUES (?,?)", (ids[index], key))
            tx.event(key, "linked", {"parent": ids[index], "child": key})
        tx.conn.execute("INSERT INTO task_links(parent_id,child_id) VALUES (?,?)", (key, root))
    tx.move(root, Move.MANUAL, TaskStatus.TODO, sets=", assignee=COALESCE(?,assignee)", args=(plan.assignee,))
    if author:
        _note(tx, root, author, "Decomposed into " + ", ".join(ids) + ". Root will wake when all children complete.")
    tx.event(root, "decomposed", {"child_ids": ids, "root_assignee": plan.assignee})
    if plan.promote:
        for key in ids:
            _settle(tx, key)
    return ids


def apply(board: KanbanStore, task: Task, plan: Plan, author: str, now: EpochSeconds) -> list[TaskId]:
    """The model call happened without locks. Reject an edit to the task it read, even a title change."""
    root = task_id(task.id)
    if isinstance(plan, Decompose) and plan.children:
        dependencies = {index: child.parents for index, child in enumerate(plan.children)}
        if any(parent not in dependencies for child in plan.children for parent in child.parents):
            raise KanbanRefused("DB rejected graph: invalid parent index")
        try:
            TopologicalSorter(dependencies).prepare()
        except CycleError:
            raise KanbanRefused("DB rejected graph: dependency cycle in children") from None

    def change(tx: _Tx) -> list[TaskId]:
        row = tx.row(root)
        if row["status"] != TaskStatus.TRIAGE:
            raise KanbanRefused("task moved out of triage before promotion")
        if any(row[k] != getattr(task, k) for k in ("title", "body", "workspace_kind", "workspace_path", "tenant")):
            raise KanbanRefused("task changed while its triage plan was being prepared")
        match plan:
            case Decompose() if plan.children:
                return _expand(tx, root, plan, author)
            case Decompose():
                _specify(tx, root, Specify(None, None, plan.assignee), author)
                return []
            case Specify():
                _specify(tx, root, plan, author)
                return []
            case _:
                assert_never(plan)

    return BoardWriter(board.db, expected=task)._write(now, change)

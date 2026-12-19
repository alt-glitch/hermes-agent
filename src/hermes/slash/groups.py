"""The handlers every surface shares, grouped by what each needs from its host (`table.Group`), and
`TERMINAL` for the commands only a terminal offers (main's `cli_only`).

A surface passes the groups its host can serve to `Table.build`; the type checker refuses a group
whose capability the host lacks, and `build` refuses a command the surface does not offer.
"""

from hermes.slash import (
    agents,
    automations,
    backup_command,
    billing,
    compress,
    cron_command,
    debug_command,
    diff,
    display_command,
    estop,
    goal_command,
    info,
    insights,
    login,
    queue,
    reload,
    reports,
    rollback,
    save_command,
    session,
    settings,
    skills,
    subcommands,
    update_command,
    workflows,
    worktree_command,
    write_approval,
)
from hermes.slash.reply import Host, Queued, Rewinds, Workdirs
from hermes.slash.table import Group

BASE = Group[Host]({
    "help": info.help_,
    "profile": info.profile,
    "bundles": skills.list_bundles,
    "blueprint": automations.blueprint,
    "suggestions": automations.review,
    "new": session.new,
    "title": session.title,
    "resume": session.resume,
    "autoprune": session.autoprune,
    "reasoning": settings.reasoning,
    "insights": insights.insights,
})

# `/steer` where the host keeps its own queue (the classic REPL; a chat's /steer is the gateway's own arm), and the
# terminal UI's and the desktop's (`main`'s `tui_gateway` words: sent as the next turn when nothing runs).
STEER = Group[Host]({"steer": queue.steer})
APP_STEER = Group[Host]({"steer": queue.steer_app})

# `/stop` where the host reaches no background work (the classic REPL; a chat's /stop is the gateway's own arm),
# and where it does (the terminal UI and the desktop).
STOP = Group[Host]({"stop": session.stop})
APP_STOP = Group[session.StopsWork]({"stop": session.stop_app})

TERMINAL = Group[Host]({
    "whoami": info.whoami,
    "version": info.version,
    "quit": session.quit_,
    "clear": session.clear,
    "redraw": session.redraw,
    "verbose": settings.verbose,
    "statusbar": settings.statusbar,
    "timestamps": settings.timestamps,
})

# The REPL's forms (main's REPL, attached to the gateway), and the terminal UI's and desktop's (main's
# `tui_gateway`: /history from the live session, /busy from its slash worker's CLI).
REPL_FORMS = Group[Host]({"history": session.history, "busy": settings.busy})
APP_FORMS = Group[Host]({"history": session.history_app, "busy": settings.busy_app, "footer": settings.footer})

REVIEW = Group[write_approval.ReviewHost]({"skills": write_approval.review, "memory": write_approval.review})
REWIND = Group[Rewinds]({"retry": session.retry, "undo": session.undo})
APP_REWIND = Group[Rewinds]({"retry": session.retry_app, "undo": session.undo_app})
CHAT_REWIND = Group[Rewinds]({"retry": session.retry_chat, "undo": session.undo_chat})
QUEUE = Group[Queued]({"queue": queue.queue})
REPORTS = Group[reports.Reports]({"status": reports.status, "usage": reports.usage})
# The terminal UI's and the desktop's forms (`main`'s `tui_gateway` answers them from the live session).
APP_REPORTS = Group[reports.Reports]({"status": reports.status_app, "usage": reports.usage_app})
CONFIG = Group[reports.Reports]({"config": reports.config})
CONTEXT = Group[reports.Breakdowns]({"context": reports.context})
APP_CONTEXT = Group[reports.Breakdowns]({"context": reports.context_app})
TOOLSETS = Group[reports.ToolsetHost]({"toolsets": reports.toolsets})
TOOLS = Group[reports.Catalogs]({"tools": reports.tools})
PLATFORMS = Group[reports.PlatformHost]({"platforms": reports.platforms})
# The terminal UI's and the desktop's prompt workflows (sent with no line), and a chat's (acknowledged first).
APP_WORKFLOWS = Group[Host]({"plan": workflows.plan_app, "learn": workflows.learn_app})
APPROVALS = Group[Host]({"approvals": settings.approvals})
CHAT_WORKFLOWS = Group[Host]({"plan": workflows.plan_chat, "learn": workflows.learn_chat})
CHAT_INFO = Group[Host]({"version": info.version_chat})
CHAT_ROLLBACK = Group[rollback.Rollbacks]({"rollback": rollback.rollback_chat})
CHAT_AGENTS = Group[agents.Watches]({"agents": agents.agents_chat})
APP_DIFF = Group[diff.Diffs]({"diff": diff.diff_app})
PAUSE = Group[Host]({"pause": estop.pause})
APP_INIT = Group[Workdirs]({"init": workflows.init_app})
CHAT_INIT = Group[Workdirs]({"init": workflows.init_chat})
CHAT_PAUSE = Group[Host]({"pause": estop.pause_chat})
CHAT_DIFF = Group[diff.Diffs]({"diff": diff.diff_chat})
CHAT_REPORTS = Group[reports.Readings]({"usage": reports.usage_chat, "context": reports.context_chat})
CHAT_SETTINGS = Group[settings.ChatHost]({"approvals": settings.approvals_chat})
APP_COMPRESS = Group[compress.Compacts]({"compress": compress.compress_app})
CHAT_COMPRESS = Group[compress.Compacts]({"compress": compress.compress_chat})
APP_QUEUE = Group[queue.ServerQueue]({"queue": queue.queue_app})
APP_YOLO = Group[settings.Bypasses]({"yolo": settings.yolo_app})
CHAT_YOLO = Group[settings.ChatBypass]({"yolo": settings.yolo_chat})
APP_GOAL = Group[goal_command.GoalHost]({"goal": goal_command.goal_app})
CHAT_GOAL = Group[goal_command.GoalHost]({"goal": goal_command.goal_chat})
APP_ASIDE = Group[session.Asides]({"btw": session.btw_app})
CHAT_ASIDE = Group[session.Asides]({"btw": session.btw_chat})
APP_BACKGROUND = Group[session.Backgrounds]({"bg": session.bg_app})
CHAT_BACKGROUND = Group[session.Backgrounds]({"bg": session.bg_chat})
APP_RELOAD = Group[reload.ReloadsSkills]({"reload": reload.reload_app})
APP_SAVE = Group[save_command.Saves]({"save": save_command.save_app})
CHAT_DISPLAY = Group[display_command.ChatDisplay]({"verbose": display_command.verbose_chat,
                                                   "footer": display_command.footer_chat})
CHAT_SAVE = Group[save_command.ChatSaves]({"save": save_command.save_chat})
APP_WORKTREE = Group[worktree_command.Worktrees]({"worktree": worktree_command.worktree_app})
CHAT_RELOAD = Group[reload.ReloadsSkills]({"reload": reload.reload_chat})
REFINE = Group[session.Refines]({"refine": session.refine})
CHAT_PERSONALITY = Group[settings.Personas]({"personality": settings.personality_chat})
APP_PERSONALITY = Group[settings.Personas]({"personality": settings.personality_app})
# `hermes curator` and `hermes kanban` as slash commands (`main` ran their handlers in-process); a chat's /kanban
# subscribes it to the cards it creates and is cut to a message's length.
SUBCOMMANDS = Group[subcommands.RunsHermes]({"curator": subcommands.curator, "kanban": subcommands.kanban,
                                             "mcp": subcommands.mcp})
CHAT_SUBCOMMANDS = Group[subcommands.ChatKanban]({"curator": subcommands.curator, "kanban": subcommands.kanban_chat})
# `main`'s classic CLI `/cron` (its terminal UI ran it through its private CLI).
CRON = Group[Host]({"cron": cron_command.cron})
BACKUP = Group[Host]({"backup": backup_command.backup})
# `/debug`: consent first; the terminal UI's is `hermes debug share`, a chat's sends only the public summary.
APP_DEBUG = Group[subcommands.RunsHermes]({"debug": debug_command.debug_app})
CHAT_DEBUG = Group[Host]({"debug": debug_command.debug_chat})
# A chat's `/update` (`main`'s gateway); the terminal UI's is the client's.
CHAT_UPDATE = Group[update_command.ChatUpdates]({"update": update_command.update_chat})
CHAT_BILLING = Group[billing.NousAccount]({"billing": billing.billing_chat})
CHAT_LOGIN = Group[login.ChatLogin]({"login": login.login_chat})

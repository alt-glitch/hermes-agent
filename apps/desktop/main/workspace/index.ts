/**
 * The workspace features for the composition root (`app.ts`): the embedded terminal, git, the
 * file channels and watching, with their handlers, what to do when a window closes, and the
 * teardown at quit.
 *
 * - `paths.ts`: every path made canonical before it is touched (any folder opens, as in `main`).
 * - `fs.ts`, `watch.ts`: the file channels and watches.
 * - `terminal.ts`, `pty-host.ts`, `pty-protocol.ts`, `shell.ts`: terminals in a utility process.
 * - `git/`: `run.ts` (every git and gh process, and the read pins), `status.ts`, `review.ts`,
 *   `branches.ts`, `github.ts`, `scan.ts`.
 */

import { app, shell, utilityProcess } from 'electron'
import { join } from 'node:path'
import type { HandlersOf, PayloadOf, PushName, TerminalOwner } from '@hermes/desktop-ipc'
import type { fsChannels } from '../../ipc/features/fs.ts'
import type { gitChannels } from '../../ipc/features/git.ts'
import type { terminalChannels } from '../../ipc/features/terminal.ts'
import type { ChildRegistry, Spawner } from '../children.ts'
import type { Logger } from '../log.ts'
import { FileOps } from './fs.ts'
import { BrowserPreviews } from './browser-previews.ts'
import type { PdfPreviews } from './pdf.ts'
import {
  addWorktree,
  branches,
  checkWorktreeUsers,
  removeWorktree,
  switchBranch,
  worktrees,
} from './git/branches.ts'
import { createPullRequest, pullRequests } from './git/github.ts'
import { commit, commitContext, push, revParse, revert, stage, unstage } from './git/review.ts'
import { Git } from './git/run.ts'
import { scanRepos } from './git/scan.ts'
import { changes, fileDiff, repoStatus } from './git/status.ts'
import { canonical, entryPath } from './paths.ts'
import { reservePaths } from './reservations.ts'
import { worktreeChecks } from './worktree-checks.ts'
import type { FromHost } from './pty-protocol.ts'
import { resolveShell, terminalEnv } from './shell.ts'
import { Terminals } from './terminal.ts'
import type { HostPort, LaunchHost, TerminalTarget } from './terminal.ts'
import { WATCH_DEFAULTS, Watches } from './watch.ts'

export interface WorkspaceDeps {
  readonly pdfs: PdfPreviews
  readonly children: ChildRegistry
  readonly log: Logger
  /** The environment every child gets (its PATH widened once the login shell answers). */
  readonly env: NodeJS.ProcessEnv
  readonly home: string
  /** Settings > Chat's data-URL cap in MB, read on each call. */
  readonly dataUrlMaxMb: () => number
  /** Settings > Sessions' default project directory: where a terminal with no folder starts. */
  readonly projectDir: () => string | null
  readonly localChatWindows: () => readonly number[] | null
  readonly terminal: (owner: TerminalOwner | undefined, cwd: string | undefined) => TerminalTarget | null
  readonly platform: NodeJS.Platform
  /** Where `dist/` is: the app's root in a tree run, `app.asar` packaged. */
  readonly appRoot: string
  readonly version: string
  readonly pushTo: <K extends PushName>(windowId: number, channel: K, payload: PayloadOf<K>) => void
}

export interface WorkspaceFeatures {
  readonly handlers: HandlersOf<typeof terminalChannels & typeof gitChannels & typeof fsChannels>
  readonly forgetWindow: (windowId: number) => void
  /** Ends every terminal (and its session) and every watch; git children stop with the registry. */
  readonly close: () => Promise<void>
}

const ignore = (): void => undefined

/** The terminal host as an Electron utility process, recorded in the child registry. */
export function utilityHost(script: string, ptyModule: string): LaunchHost {
  return children => {
    const listeners: ((message: FromHost) => void)[] = []
    let post: HostPort['post'] = ignore
    const spawner: Spawner = (command, args) => {
      const proc = utilityProcess.fork(command, [...args], {
        serviceName: 'Hermes terminal',
        stdio: 'ignore',
      })
      // oxlint-disable-next-line unicorn/require-post-message-target-origin -- a utility process, not a window
      post = message => proc.postMessage(message)
      proc.on('message', (message: FromHost) => {
        for (const listener of listeners) listener(message)
      })
      const exited = new Promise<number | null>(resolve => proc.once('exit', code => resolve(code)))
      return {
        get pid() {
          return proc.pid
        },
        kill: signal => {
          if (signal === 'SIGKILL' && proc.pid !== undefined) {
            try {
              process.kill(proc.pid, 'SIGKILL')
            } catch {
              // Gone already.
            }
          } else proc.kill()
        },
        exited,
      }
    }
    const child = children.spawn('terminal host', script, [ptyModule], {}, spawner)
    return { child, port: { post: message => post(message), onMessage: fn => void listeners.push(fn) } }
  }
}

/** `HERMES_DESKTOP_GIT` / `HERMES_DESKTOP_GH` name a binary; otherwise PATH (the widened one) finds it. */
const tool = (env: NodeJS.ProcessEnv, name: string): string =>
  env[`HERMES_DESKTOP_${name.toUpperCase()}`] ?? name

export function workspaceFeatures(deps: WorkspaceDeps): WorkspaceFeatures {
  const { children, home, platform } = deps
  const checks = worktreeChecks(deps.localChatWindows, (id, request) =>
    deps.pushTo(id, 'git.worktreeCheck', request),
  )
  const files = new FileOps({
    home,
    recoveryDir: join(app.getPath('userData'), 'recovery'),
    dataUrlMaxMb: deps.dataUrlMaxMb,
    trash: path => shell.trashItem(path),
  })
  const previews = new BrowserPreviews(app.getPath('temp'), url => shell.openExternal(url))
  const watches = new Watches({
    home,
    options: { ...WATCH_DEFAULTS, platform },
    push: (windowId, change) => deps.pushTo(windowId, 'watch.changed', change),
    onStorm: path => deps.log.warn('watch', 'event storm; polling instead', { path }),
  })
  const terminals = new Terminals({
    children,
    launch: utilityHost(
      join(deps.appRoot, 'dist', 'pty-host.cjs'),
      join(deps.appRoot, 'dist', 'native', 'node-pty'),
    ),
    home,
    projectDir: deps.projectDir,
    shell: () => resolveShell(deps.env, platform),
    env: () => terminalEnv(deps.env, platform, deps.version),
    output: (windowId, payload) => deps.pushTo(windowId, 'terminal.output', payload),
    exited: (windowId, payload) => deps.pushTo(windowId, 'terminal.exited', payload),
    log: deps.log,
  })
  const git = new Git({ children, env: () => deps.env, git: tool(deps.env, 'git'), gh: tool(deps.env, 'gh') })
  const repo = (path: string): Promise<string> => canonical(path, home)
  const localProfile = (windowId: number, profile?: string) =>
    profile && deps.localChatWindows()?.includes(windowId)
      ? [deps.env['HERMES_HOME'] ?? home, profile].join('\0')
      : undefined

  const guardEdits =
    (windowId: number, edits: readonly string[] = []) =>
    async (...targets: string[]) => {
      const others = await checks.others(windowId)
      const drafts = others.filter(use => use.kind === 'edit')
      for (const path of edits) drafts.push({ kind: 'edit', path })
      if (drafts.length) await Promise.all(targets.map(target => checkWorktreeUsers(target, drafts, home)))
    }

  const handlers: WorkspaceFeatures['handlers'] = {
    'fs.list': ({ path, showIgnored }) =>
      files.list(path, showIgnored === undefined ? undefined : { git, showIgnored }),
    'fs.gitRoot': ({ path }) => files.gitRoot(path),
    'fs.readText': ({ path, profile }, caller) =>
      files.readText(path, localProfile(caller.windowId, profile)),
    'fs.readDataUrl': ({ path, attach }) => files.readDataUrl(path, attach === true),
    'fs.previewHtml': ({ html }) => previews.open(html),
    'fs.previewPdf': (input, caller) => {
      if ('dataUrl' in input) return deps.pdfs.prepare(caller.windowId, input.dataUrl)
      deps.pdfs.release(caller.windowId, input.release)
      return null
    },
    'fs.writeText': ({ path, text, expected, profile }, caller) =>
      files.writeText(path, text, expected, localProfile(caller.windowId, profile)),
    'fs.rename': ({ path, name, edits }, caller) =>
      files.rename(path, name, guardEdits(caller.windowId, edits)),
    'fs.trash': ({ path, edits }, caller) => files.trash(path, guardEdits(caller.windowId, edits)),
    'watch.start': ({ path }, caller) => watches.start(caller.windowId, path),
    'watch.stop': ({ id }, caller) => watches.stop(caller.windowId, id),

    'terminal.start': ({ owner, cwd, cols, rows }, caller) => {
      const target = deps.terminal(owner, cwd)
      if (!target) return { ok: false, reason: 'The terminal host is unavailable. Check the active gateway.' }
      return terminals.start(caller.windowId, { cols, rows, ...(cwd === undefined ? {} : { cwd }) }, target)
    },
    'terminal.attach': ({ id }, caller) => terminals.attach(caller.windowId, id),
    'terminal.write': ({ id, data }, caller) => terminals.write(caller.windowId, id, data),
    'terminal.resize': ({ id, cols, rows }, caller) => terminals.resize(caller.windowId, id, cols, rows),
    'terminal.cwd': ({ id }, caller) => terminals.cwd(caller.windowId, id),
    'terminal.dispose': ({ id }, caller) => terminals.dispose(caller.windowId, id),

    'git.status': ({ repo: path }) => repo(path).then(root => repoStatus(git, root)),
    'git.changes': ({ repo: path, scope, ref }) => repo(path).then(root => changes(git, root, scope, ref)),
    'git.diff': ({ repo: path, file, scope, ref }) =>
      repo(path).then(root => fileDiff(git, root, file, scope, ref)),
    'git.stage': async ({ repo: path, files: list, version }) => {
      const root = await repo(path)
      await stage(git, root, list, version)
    },
    'git.unstage': async ({ repo: path, files: list, version }) => {
      const root = await repo(path)
      await unstage(git, root, list, version)
    },
    'git.revert': async ({ repo: path, files: list, version, edits }, caller) => {
      const root = await repo(path)
      const target = list?.length === 1 && list[0] ? (await entryPath(join(root, list[0]), home)).path : root
      const release = reservePaths(target)
      try {
        await guardEdits(caller.windowId, edits)(target)
        await revert(git, root, list, version)
      } finally {
        release()
      }
    },
    'git.commit': async ({ repo: path, message, push: andPush, stagedOnly, indexVersion }) =>
      commit(git, await repo(path), message, andPush, stagedOnly, indexVersion),
    'git.push': async ({ repo: path, branch }) => push(git, await repo(path), branch),
    'git.commitContext': ({ repo: path }) => repo(path).then(root => commitContext(git, root)),
    'git.revParse': ({ repo: path, ref }) => repo(path).then(root => revParse(git, root, ref)),
    'git.branches': ({ repo: path }) => repo(path).then(root => branches(git, root)),
    'git.switch': async ({ repo: path, branch, edits }, caller) =>
      switchBranch(git, await repo(path), branch, guardEdits(caller.windowId, edits)),
    'git.worktrees': ({ repo: path }) => repo(path).then(root => worktrees(git, root)),
    'git.worktreeUsage': ({ request, uses }, caller) => checks.reply(caller.windowId, request, uses),
    'git.worktreeAdd': async ({ repo: path, edits, ...request }, caller) =>
      addWorktree(git, await repo(path), request, guardEdits(caller.windowId, edits)),
    'git.worktreeRemove': async ({ repo: path, path: tree, force, selection }, caller) => {
      const target = await repo(tree)
      const release = reservePaths(target)
      try {
        const others = await checks.others(caller.windowId)
        await checkWorktreeUsers(target, [...(selection?.uses ?? []), ...others], home)
        await removeWorktree(git, await repo(path), target, force, selection?.identity)
      } finally {
        release()
      }
    },
    'git.scan': ({ roots, depth }) => scanRepos(roots, depth ?? 3, home, platform),
    'git.prs': ({ repo: path, branches: names, numbers }) =>
      repo(path).then(root => pullRequests(git, root, names, numbers)),
    'git.createPr': async ({ repo: path, branch }) => createPullRequest(git, await repo(path), branch),
  }

  return {
    handlers,
    forgetWindow: windowId => {
      deps.pdfs.forget(windowId)
      checks.forgetWindow(windowId)
      terminals.forgetWindow(windowId)
      watches.forgetWindow(windowId)
    },
    close: async () => {
      watches.closeAll()
      await Promise.all([terminals.close(), previews.close()])
    },
  }
}

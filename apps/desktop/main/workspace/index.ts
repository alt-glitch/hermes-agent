/**
 * The workspace features for the composition root (`app.ts`): the embedded terminal, git, the
 * file channels and watching, with their handlers, what to do when a window closes, and the
 * teardown at quit.
 *
 * - `grants.ts`: which folders the renderer may touch (read it first).
 * - `fs.ts`, `watch.ts`: the file channels and watches inside those folders.
 * - `terminal.ts`, `pty-host.ts`, `pty-protocol.ts`, `shell.ts`: terminals in a utility process.
 * - `git/`: `run.ts` (every git and gh process, and the read pins), `status.ts`, `review.ts`,
 *   `branches.ts`, `github.ts`, `scan.ts`.
 */

import { dialog, shell, utilityProcess } from 'electron'
import type { BrowserWindow } from 'electron'
import { join } from 'node:path'
import type { Caller, HandlersOf, PayloadOf, PushName } from '@hermes/desktop-ipc'
import type { fsChannels } from '../../ipc/features/fs.ts'
import type { gitChannels } from '../../ipc/features/git.ts'
import type { terminalChannels } from '../../ipc/features/terminal.ts'
import type { ChildRegistry, Spawner } from '../children.ts'
import { JsonFile } from '../json-file.ts'
import type { Logger } from '../log.ts'
import { FileOps } from './fs.ts'
import { addWorktree, branches, removeWorktree, switchBranch, worktrees } from './git/branches.ts'
import { createPullRequest, pullRequests } from './git/github.ts'
import { commit, commitContext, push, revParse, revert, stage, unstage } from './git/review.ts'
import { Git } from './git/run.ts'
import { scanRepos } from './git/scan.ts'
import { changes, fileDiff, repoStatus } from './git/status.ts'
import { grantsCodec, Outside, Workspaces } from './grants.ts'
import type { FromHost } from './pty-protocol.ts'
import { resolveShell, terminalEnv } from './shell.ts'
import { Terminals } from './terminal.ts'
import type { HostPort, LaunchHost } from './terminal.ts'
import { WATCH_DEFAULTS, Watches } from './watch.ts'

export interface WorkspaceDeps {
  readonly children: ChildRegistry
  readonly log: Logger
  /** The environment every child gets (its PATH widened once the login shell answers). */
  readonly env: NodeJS.ProcessEnv
  readonly userData: string
  readonly home: string
  readonly platform: NodeJS.Platform
  /** Where `dist/` is: the app's root in a tree run, `app.asar` packaged. */
  readonly appRoot: string
  readonly version: string
  readonly window: (windowId: number) => BrowserWindow | null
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
  const grants = new Workspaces({
    saved: new JsonFile(join(deps.userData, 'workspace-grants.json'), grantsCodec),
    projectDirFile: join(deps.userData, 'project-dir.json'),
    home,
  })
  const files = new FileOps({ grants, home, trash: path => shell.trashItem(path) })
  const watches = new Watches({
    grants,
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
    grants,
    home,
    shell: () => resolveShell(deps.env, platform),
    env: () => terminalEnv(deps.env, platform, deps.version),
    output: (windowId, payload) => deps.pushTo(windowId, 'terminal.output', payload),
    exited: (windowId, payload) => deps.pushTo(windowId, 'terminal.exited', payload),
    log: deps.log,
  })
  const git = new Git({ children, env: () => deps.env, git: tool(deps.env, 'git'), gh: tool(deps.env, 'gh') })
  const repo = async (path: string): Promise<string> => (await grants.inside(path)).path
  /** Files named relative to a repository must stay inside the workspace too. */
  const within = async (root: string, list: readonly string[] | null): Promise<readonly string[] | null> => {
    if (list !== null) await Promise.all(list.map(file => grants.inside(join(root, file))))
    return list
  }
  /** Reads answer `empty` for a path outside the workspaces; changes reject. */
  const read = async <T>(path: string, empty: T, work: (root: string) => Promise<T>): Promise<T> => {
    let root
    try {
      root = await repo(path)
    } catch (error) {
      if (error instanceof Outside) return empty
      throw error
    }
    return work(root)
  }

  const ask = async (caller: Caller, path: string | undefined): Promise<string | null> => {
    const parent = deps.window(caller.windowId)
    if (path !== undefined) {
      const covering = await grants.covering(path)
      if (covering !== null) return covering
      const options = {
        type: 'question' as const,
        message: `Let Hermes open files in “${path}”?`,
        detail: 'Hermes can then read, change and watch the files in this folder, and run git there.',
        buttons: ['Cancel', 'Allow'],
        cancelId: 0,
        defaultId: 1,
      }
      const answer =
        parent === null ? await dialog.showMessageBox(options) : await dialog.showMessageBox(parent, options)
      return answer.response === 1 ? grants.grant(path) : null
    }
    const options = { properties: ['openDirectory' as const, 'createDirectory' as const] }
    const picked =
      parent === null ? await dialog.showOpenDialog(options) : await dialog.showOpenDialog(parent, options)
    const folder = picked.canceled ? undefined : picked.filePaths[0]
    return folder === undefined ? null : grants.grant(folder)
  }

  const handlers: WorkspaceFeatures['handlers'] = {
    'workspace.grant': ({ path }, caller) => ask(caller, path),
    'workspace.roots': () => grants.roots(),
    'fs.list': ({ path }) => files.list(path),
    'fs.gitRoot': ({ path }) => files.gitRoot(path),
    'fs.readText': ({ path }) => files.readText(path),
    'fs.readDataUrl': ({ path, purpose }) => files.readDataUrl(path, purpose),
    'fs.writeText': ({ path, text }) => files.writeText(path, text),
    'fs.rename': ({ path, name }) => files.rename(path, name),
    'fs.trash': ({ path }) => files.trash(path),
    'watch.start': ({ path }, caller) => watches.start(caller.windowId, path),
    'watch.stop': ({ id }, caller) => watches.stop(caller.windowId, id),

    'terminal.start': ({ cwd, cols, rows }, caller) =>
      terminals.start(caller.windowId, { cols, rows, ...(cwd === undefined ? {} : { cwd }) }),
    'terminal.attach': ({ id }, caller) => terminals.attach(caller.windowId, id),
    'terminal.write': ({ id, data }, caller) => terminals.write(caller.windowId, id, data),
    'terminal.resize': ({ id, cols, rows }, caller) => terminals.resize(caller.windowId, id, cols, rows),
    'terminal.cwd': ({ id }, caller) => terminals.cwd(caller.windowId, id),
    'terminal.dispose': ({ id }, caller) => terminals.dispose(caller.windowId, id),

    'git.status': ({ repo: path }) => read(path, null, root => repoStatus(git, root)),
    'git.changes': ({ repo: path, scope, ref }) =>
      read(path, { files: [], base: null }, root => changes(git, root, scope, ref)),
    'git.diff': ({ repo: path, file, scope, ref }) =>
      read(path, '', async root => {
        await within(root, [file])
        return fileDiff(git, root, file, scope, ref)
      }),
    'git.stage': async ({ repo: path, files: list }) => {
      const root = await repo(path)
      await stage(git, root, await within(root, list))
    },
    'git.unstage': async ({ repo: path, files: list }) => {
      const root = await repo(path)
      await unstage(git, root, await within(root, list))
    },
    'git.revert': async ({ repo: path, files: list }) => {
      const root = await repo(path)
      await revert(git, root, await within(root, list))
    },
    'git.commit': async ({ repo: path, message, push: andPush }) =>
      commit(git, await repo(path), message, andPush),
    'git.push': async ({ repo: path }) => push(git, await repo(path)),
    'git.commitContext': ({ repo: path }) =>
      read(path, { diff: '', recent: '' }, root => commitContext(git, root)),
    'git.revParse': ({ repo: path, ref }) => read(path, null, root => revParse(git, root, ref)),
    'git.branches': ({ repo: path }) => read(path, [], root => branches(git, root)),
    'git.switch': async ({ repo: path, branch }) => switchBranch(git, await repo(path), branch),
    'git.worktrees': ({ repo: path }) => read(path, [], root => worktrees(git, root)),
    'git.worktreeAdd': async ({ repo: path, ...request }) => addWorktree(git, await repo(path), request),
    'git.worktreeRemove': async ({ repo: path, path: tree, force }) =>
      removeWorktree(git, await repo(path), await repo(tree), force),
    'git.scan': ({ roots, depth }) => scanRepos(roots, depth ?? 3, home, platform),
    'git.prs': ({ repo: path, branches: names, numbers }) =>
      read(path, { ghReady: false, prs: [] }, root => pullRequests(git, root, names, numbers)),
    'git.createPr': async ({ repo: path }) => createPullRequest(git, await repo(path)),
  }

  return {
    handlers,
    forgetWindow: windowId => {
      terminals.forgetWindow(windowId)
      watches.forgetWindow(windowId)
    },
    close: async () => {
      watches.closeAll()
      await terminals.close()
    },
  }
}

import type { Worktree, WorktreeUse } from '@hermes/desktop-ipc'
import { useState } from 'react'
import { type Services, useServices } from '../app/services'
import { DialogFrame } from '../menus/dialogs'
import './worktree-dialog.css'

/** Keep the choices from when the user opened the menu. A refresh must not
 * substitute a different checkout while the confirmation is on screen. */
export interface Removal {
  readonly cwd: string
  readonly repo: string
  readonly choices: readonly Worktree[]
}

function worktreeUsers({ workspace, conversations, sessions, backends }: Services): WorktreeUse[] {
  if (backends.connection !== 'local') throw new Error('Only local worktrees can be removed.')
  const uses: WorktreeUse[] = []
  for (const key of workspace.edits.drafts.get().keys()) {
    uses.push({ kind: 'edit', path: key.slice(key.indexOf('\0') + 1) })
  }
  for (const tab of workspace.terminals.state.get().tabs) {
    const { cwd } = tab.details.get()
    if (cwd) uses.push({ kind: 'terminal', path: cwd })
  }
  for (const path of conversations.runningFolders()) uses.push({ kind: 'chat', path })
  for (const group of workspace.tabs.state.get().groups) {
    for (const tab of group.tabs) {
      const { route, profile } = tab
      let folder = workspace.directory(tab)
      if (route.kind === 'session') {
        const live = conversations.peek(profile, route.session)
        const header =
          live?.transcript.get().header ??
          sessions(profile)
            .state.get()
            .value?.sessions.find(row => row.id === route.session)
        folder = header ? header.cwd : (live?.initialCwd ?? null)
      }
      if (folder) uses.push({ kind: 'chat', path: folder })
    }
  }
  return uses
}

export const RemoveWorktree = ({
  selection,
  close,
}: {
  readonly selection: Removal
  readonly close: () => void
}) => {
  const services = useServices()
  const { bridge, workspace, t } = services
  const [path, setPath] = useState(selection.choices[0]?.path)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const tree = selection.choices.find(choice => choice.path === path)
  const remove = async () => {
    if (pending || !tree?.identity) return
    setPending(true)
    try {
      await bridge.invoke('git.worktreeRemove', {
        repo: selection.repo,
        path: tree.path,
        force: false,
        selection: { identity: tree.identity, uses: worktreeUsers(services) },
      })
      close()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      if (workspace.checkout.state.get().scope === selection.cwd) void workspace.checkout.load(selection.cwd)
      setPending(false)
    }
  }
  const title = t.t('sidebar.projects.removeWorktree')
  return (
    <DialogFrame
      open
      title={title}
      description="This deletes the worktree folder and keeps its branch. Only clean worktrees can be removed."
      onOpenChange={open => {
        if (!open && !pending) close()
      }}
    >
      <div className="worktree-form">
        <select
          className="app-dialog-input"
          aria-label={t.t('githubPrLink.branch')}
          disabled={pending}
          value={path}
          onChange={event => {
            setPath(event.currentTarget.value)
            setError('')
          }}
        >
          {selection.choices.map(choice => (
            <option value={choice.path} key={choice.path}>
              {choice.branch}
            </option>
          ))}
        </select>
        <small className="worktree-path">{path}</small>
        {error && (
          <p className="app-dialog-error" role="alert">
            {error}
          </p>
        )}
        <div className="app-dialog-footer">
          <button type="button" className="app-dialog-button" disabled={pending} onClick={close}>
            {t.t('common.cancel')}
          </button>
          <button
            type="button"
            className="app-dialog-button"
            data-variant="danger"
            disabled={pending || !tree?.identity}
            onClick={() => void remove()}
          >
            {pending ? t.t('sidebar.row.deleting') : title}
          </button>
        </div>
      </div>
    </DialogFrame>
  )
}

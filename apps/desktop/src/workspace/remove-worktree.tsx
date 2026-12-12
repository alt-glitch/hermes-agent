import type { Worktree } from '@hermes/desktop-ipc'
import { useState } from 'react'
import { useServices } from '../app/services'
import { DialogFrame } from '../menus/dialogs'
import { gitError } from './git-error'
import { worktreeUsers } from './worktree-users'
import './worktree-dialog.css'

/** Keep the choices from when the user opened the menu. A refresh must not
 * substitute a different checkout while the confirmation is on screen. */
export interface Removal {
  readonly cwd: string
  readonly repo: string
  readonly choices: readonly Worktree[]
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
      setError(gitError(reason))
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

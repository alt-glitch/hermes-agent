/** A named project belongs to the selected agent, irrespective of the active composer.
 * A folder is optional. Filing an existing chat never moves its working directory. */
import { useEffect, useState } from 'react'
import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import { DialogFrame } from './dialogs'
import { createProject, type ProjectChat } from './session-actions'
import './project-dialog.css'

const NAME_MAX = 25

export const ProjectDialog = ({
  profile,
  close,
  chat,
}: {
  readonly profile: string
  readonly close: () => void
  readonly chat?: ProjectChat
}) => {
  const services = useServices()
  const { t, backends, bridge } = services
  const [existing, setExisting] = useState<string[]>([])
  const [value, setValue] = useState('')
  const [folder, setFolder] = useState<string | null>(null)
  const [picking, setPicking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => {
    let current = true
    void backends
      .client(profile)
      .then(client => client.call('projects.list'))
      .then(page => {
        if (current) setExisting(page.projects.map(item => item.name.trim().toLowerCase()))
        return page
      })
      .catch(() => undefined) // The server checks uniqueness on the write as well.
    return () => {
      current = false
    }
  }, [backends, profile])

  const name = value.trim()
  const problem =
    value.length > NAME_MAX
      ? `Use ${NAME_MAX} characters or fewer so the name fits in the sidebar.`
      : existing.includes(name.toLowerCase())
        ? `A project named “${name}” already exists for this agent.`
        : ''
  const blocked = !name || !!problem || busy || picking
  const choose = async () => {
    setPicking(true)
    setError('')
    try {
      const [selected] = await bridge.invoke('dialog.open', {
        mode: 'directory',
        multiple: false,
        title: t.t('commandCenter.openFolder'),
      })
      if (selected) setFolder(selected.path)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setPicking(false)
    }
  }
  const submit = async () => {
    if (blocked) return
    setBusy(true)
    setError('')
    try {
      await createProject(services, profile, name, folder, chat)
      close()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
      setBusy(false)
    }
  }
  const owner = profile === 'default' ? 'Hermes' : profile
  return (
    <DialogFrame
      open
      onOpenChange={shown => {
        if (!shown && !busy) close()
      }}
      title="Create a new project"
      description={
        chat ? `Create a project for ${owner} and move ${chat.title}.` : `Create a project for ${owner}.`
      }
    >
      <form
        className="project-create"
        onSubmit={event => {
          event.preventDefault()
          void submit()
        }}
      >
        <label>
          Name
          <input
            className="app-dialog-input"
            value={value}
            disabled={busy}
            placeholder="Launch prep"
            aria-invalid={!!problem}
            onChange={event => {
              setValue(event.currentTarget.value)
              setError('')
            }}
          />
        </label>
        {(problem || error) && (
          <p role="alert" className="app-dialog-error">
            {problem || error}
          </p>
        )}
        {backends.connection === 'local' && (
          <div className="project-folder">
            Folder <small>Optional</small>
            {folder ? (
              <div>
                <span title={folder}>{folder}</span>
                <button
                  type="button"
                  aria-label="Remove folder"
                  disabled={busy}
                  onClick={() => {
                    setFolder(null)
                    setError('')
                  }}
                >
                  <Codicon name="close" />
                </button>
              </div>
            ) : (
              <button
                className="app-dialog-button"
                type="button"
                disabled={busy || picking}
                onClick={() => void choose()}
              >
                <Codicon name="folder-opened" /> {picking ? 'Choosing folder…' : 'Attach folder…'}
              </button>
            )}
          </div>
        )}
        <div className="app-dialog-footer">
          <button className="app-dialog-button" type="button" disabled={busy} onClick={close}>
            {t.t('common.cancel')}
          </button>
          <button className="app-dialog-button" data-variant="primary" type="submit" disabled={blocked}>
            {busy ? 'Creating…' : chat ? 'Create and move' : 'Create project'}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
}

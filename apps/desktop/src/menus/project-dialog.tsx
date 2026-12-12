/** A named project belongs to the selected agent, irrespective of the active composer.
 * A folder is optional. Filing an existing chat never moves its working directory. */
import { useEffect, useState } from 'react'
import { useServices, type Services } from '../app/services'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import { DialogFrame } from './dialogs'
import { createProject, type ProjectChat } from './session-actions'
import './project-dialog.css'

export const PROJECT_NAME_MAX = 25

export const chooseProjectFolder = async ({ bridge, backends, t }: Services) => {
  if (backends.connection !== 'local') return
  const [folder] = await bridge.invoke('dialog.open', {
    mode: 'directory',
    multiple: false,
    title: t.t('commandCenter.openFolder'),
  })
  return folder?.path
}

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
  const { t, backends } = services
  const projects = services.workspace.projectsFor(profile)
  const existing = useStore(projects.state, page => page.value?.projects)
  const [value, setValue] = useState('')
  const [folder, setFolder] = useState<string | null>(null)
  const [picking, setPicking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => void projects.reload(), [projects])

  const name = value.trim()
  const problem =
    value.length > PROJECT_NAME_MAX
      ? t.t('features.portalProjects.nameTooLong', { max: PROJECT_NAME_MAX })
      : existing?.some(item => item.name.trim().toLowerCase() === name.toLowerCase())
        ? t.t('features.portalProjects.nameDuplicate', { name })
        : ''
  const blocked = !name || !!problem || busy || picking
  const choose = async () => {
    setPicking(true)
    setError('')
    try {
      const selected = await chooseProjectFolder(services)
      if (selected) setFolder(selected)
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
      title={t.t('features.portalProjects.createTitle')}
      description={
        chat
          ? t.t('features.portalProjects.createForAgentAndMove', { agent: owner, session: chat.title })
          : t.t('features.portalProjects.createForAgent', { agent: owner })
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
          {t.t('features.portalProjects.nameLabel')}
          <input
            className="app-dialog-input"
            value={value}
            disabled={busy}
            placeholder={t.t('features.portalProjects.namePlaceholder')}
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
            {t.t('features.portalProjects.folderLabel')}{' '}
            <small>{t.t('features.portalProjects.optionalLabel')}</small>
            {folder ? (
              <div>
                <span title={folder}>{folder}</span>
                <button
                  type="button"
                  aria-label={t.t('features.portalProjects.removeFolder')}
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
                <Codicon name="folder-opened" />{' '}
                {t.t(
                  picking ? 'features.portalProjects.choosingFolder' : 'features.portalProjects.attachFolder',
                )}
              </button>
            )}
          </div>
        )}
        <div className="app-dialog-footer">
          <button className="app-dialog-button" type="button" disabled={busy} onClick={close}>
            {t.t('common.cancel')}
          </button>
          <button className="app-dialog-button" data-variant="primary" type="submit" disabled={blocked}>
            {t.t(
              busy
                ? 'features.portalProjects.creating'
                : chat
                  ? 'features.portalProjects.createAndMove'
                  : 'features.portalProjects.createProject',
            )}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
}

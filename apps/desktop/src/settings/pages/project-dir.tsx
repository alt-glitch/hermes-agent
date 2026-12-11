/**
 * Chats & History > Default project directory: where new chats and terminals start. The folder is
 * the desktop's own setting (`settings.get`/`settings.set {projectDir}`, `project-dir.json`);
 * Choose picks one with the system's folder dialog (`dialog.open`), Clear forgets it.
 *
 * Unset, main names what it falls back to (the user's home folder, `app.getPath('home')`). The
 * bridge does not say yet (desktop-main is asked for `projectDirDefault`); until it does, the
 * row reads `~`, which is that folder.
 */

import type { ResultOf } from '@hermes/desktop-ipc'
import { IconFolderOpen } from '@tabler/icons-react'
import { useEffect, useState } from 'react'

import { useServices } from '../../app/services'
import { Button } from '../blocks'
import { SettingRow } from '../row'

type DesktopSettings = ResultOf<'settings.get'>

/** The fallback folder's name when the bridge gives one (`projectDirDefault`), else null. */
const fallbackOf = (settings: DesktopSettings): string | null => {
  if (!('projectDirDefault' in settings)) return null
  const named: unknown = settings.projectDirDefault
  return typeof named === 'string' && named !== '' ? named : null
}

type State =
  | { readonly kind: 'loading' }
  | { readonly kind: 'ready'; readonly dir: string | null; readonly fallback: string | null }

export const useProjectDir = (): {
  readonly state: State
  readonly busy: boolean
  readonly failure: string | null
  choose(): Promise<void>
  clear(): Promise<void>
} => {
  const { bridge, t } = useServices()
  const [state, setState] = useState<State>({ kind: 'loading' })
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    const apply = (settings: DesktopSettings): void => {
      if (live) setState({ kind: 'ready', dir: settings.projectDir, fallback: fallbackOf(settings) })
    }
    bridge.invoke('settings.get').then(apply, () => undefined)
    const off = bridge.on('settings.changed', apply)
    return () => {
      live = false
      off()
    }
  }, [bridge])
  const write = async (projectDir: string | null, failed: string): Promise<void> => {
    setBusy(true)
    setFailure(null)
    try {
      const settings = await bridge.invoke('settings.set', { projectDir })
      setState({ kind: 'ready', dir: settings.projectDir, fallback: fallbackOf(settings) })
    } catch {
      setFailure(failed)
    } finally {
      setBusy(false)
    }
  }
  return {
    state,
    busy,
    failure,
    choose: async () => {
      const picked = await bridge.invoke('dialog.open', { mode: 'directory', multiple: false })
      const dir = picked[0]?.path
      if (dir !== undefined) await write(dir, t.t('settings.sessions.updateDirFailed'))
    },
    clear: () => write(null, t.t('settings.sessions.clearDirFailed')),
  }
}

/** The row; `compact` is the portal's (the title stays the setting's name). */
export const ProjectDirRow = ({ compact }: { readonly compact: boolean }) => {
  const { t } = useServices()
  const project = useProjectDir()
  const dir = project.state.kind === 'ready' ? project.state.dir : null
  const fallback = project.state.kind === 'ready' ? (project.state.fallback ?? '~') : '~'
  return (
    <>
      <SettingRow
        control={
          <span className="s-inline">
            <Button disabled={project.busy} onClick={() => void project.choose()}>
              <IconFolderOpen aria-hidden={compact} size={14} />
              {t.t(dir === null ? 'settings.sessions.choose' : 'settings.sessions.change')}
            </Button>
            {dir !== null && (
              <Button disabled={project.busy} onClick={() => void project.clear()}>
                {t.t('settings.sessions.clear')}
              </Button>
            )}
          </span>
        }
        description={dir ?? t.t('settings.sessions.defaultsTo', { label: fallback })}
        label={compact ? t.t('settings.sessions.defaultDirTitle') : (dir ?? t.t('settings.sessions.notSet'))}
      />
      {project.failure !== null && (
        <p className="s-error" role="alert">
          {project.failure}
        </p>
      )}
    </>
  )
}

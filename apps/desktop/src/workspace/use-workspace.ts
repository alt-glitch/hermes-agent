import type { ProjectFolder } from '@hermes/wire'
import type { Transcript } from '../transcript/types'
import { useServices } from '../app/services'
import { owner as projectOwner } from '../core/ids'
import { useLive } from '../conversation/chat-view'
import { useStore } from '../core/react'
import type { ReadStore } from '../core/store'
import { shownStatus } from '../transcript/view'

const EMPTY: ReadStore<Transcript | null> = { get: () => null, subscribe: () => () => undefined }

/** Resolve the active chat once, including its owner. A native picker can
 * outlive the chat it was opened for, so never retarget after awaiting it. */
export const useWorkspace = () => {
  const { backends, workspace, bridge, t, toasts, sessions } = useServices()
  const tab = useStore(workspace.tabs.active)
  const { route: current, profile } = tab
  const owner = current.kind === 'session' ? current.owner : null
  const session = current.kind === 'session' ? current.session : null
  const local = backends.connection === 'local' && (owner === null || owner.connection === 'local')
  const remote =
    backends.connection !== 'local' &&
    (session === null || (owner?.connection === backends.connection && owner.profile === profile))
  const live = useLive(profile, session)
  const stream = live?.transcript ?? EMPTY
  const busy = useStore(stream, value => value !== null && shownStatus(value).running)
  const header = useStore(stream, value => value?.header)
  const listed = useStore(sessions(profile).state, value =>
    session === null ? null : value.value?.sessions.find(row => row.id === session),
  )
  const chosen = useStore(tab.folder)
  const defaultDir = useStore(workspace.defaultDir, value => value.value)
  const draft = chosen === undefined ? defaultDir : chosen
  const cwd = session === null ? draft : ((header ?? listed)?.cwd ?? live?.initialCwd ?? null)

  const change = async (
    next?: Pick<ProjectFolder, 'path'> & { readonly source?: string },
  ): Promise<boolean> => {
    if (busy || (!local && (!remote || !next))) return false
    try {
      const folder = next
        ? next.path
        : (
            await bridge.invoke('dialog.open', {
              mode: 'directory',
              multiple: false,
              title: t.t('rightSidebar.changeCwdTitle'),
            })
          )[0]?.path
      if (!folder || workspace.tabs.active.get() !== tab) return false
      if (folder === cwd) return true
      if (session === null) {
        workspace.tabs.chooseFolder(
          tab,
          next ? { owner: projectOwner(backends.connection, profile), path: folder } : folder,
        )
      } else {
        const client = await backends.client(profile)
        if (workspace.tabs.active.get() !== tab) return false
        await client.call('sessions.update', {
          session,
          cwd: folder,
          ...(next?.source ? { cwd_source: next.source } : {}),
        })
      }
      return true
    } catch (reason) {
      toasts.show({
        kind: 'error',
        title: t.t('rightSidebar.changeCwdTitle'),
        message: reason instanceof Error ? reason.message : String(reason),
      })
      return false
    }
  }

  const home = (): void => {
    if (busy || !cwd) return
    workspace.tabs.startIn(profile, null)
  }
  return { profile, busy, cwd, local, remote, change, home, live }
}

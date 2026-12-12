import type { Transcript } from '../transcript/types'
import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { useLive } from '../conversation/chat-view'
import { useStore } from '../core/react'
import type { ReadStore } from '../core/store'
import { shownStatus } from '../transcript/view'

const EMPTY: ReadStore<Transcript | null> = { get: () => null, subscribe: () => () => undefined }

/** Resolve the active chat once, including its owner. A native picker can
 * outlive the chat it was opened for, so never retarget after awaiting it. */
export const useWorkspace = () => {
  const { backends, chat, workspace, bridge, t, toasts, sessions } = useServices()
  const { draftProfile, newChat } = useCommands()
  const current = useStore(chat)
  const draftOwner = useStore(draftProfile)
  const owner = current.kind === 'session' ? current.owner : null
  const profile = (current.kind === 'session' ? owner?.profile : draftOwner) ?? backends.home()
  const session = current.kind === 'session' ? current.session : null
  const local = owner === null || owner.connection === 'local'
  const live = useLive(profile, session)
  const stream = live?.transcript ?? EMPTY
  const busy = useStore(stream, value => value !== null && shownStatus(value).running)
  const header = useStore(stream, value => value?.header)
  const listed = useStore(sessions(profile).state, value =>
    session === null ? null : value.value?.sessions.find(row => row.id === session),
  )
  const chosen = useStore(workspace.draft)
  const defaultDir = useStore(workspace.defaultDir, value => value.value)
  const draft = chosen?.profile === profile ? chosen.cwd : defaultDir
  const cwd = session === null ? draft : ((header ?? listed)?.cwd ?? live?.initialCwd ?? null)

  const change = async (next?: string): Promise<void> => {
    if (!local || busy) return
    try {
      const folder =
        next ??
        (
          await bridge.invoke('dialog.open', {
            mode: 'directory',
            multiple: false,
            title: t.t('rightSidebar.changeCwdTitle'),
          })
        )[0]?.path
      if (!folder || folder === cwd) return
      if (session === null) {
        if (chat.get() === current && draftProfile.get() === draftOwner)
          workspace.draft.set({ profile, cwd: folder })
      } else {
        const client = await backends.client(profile)
        await client.call('sessions.update', { session, cwd: folder })
      }
    } catch (reason) {
      toasts.show({
        kind: 'error',
        title: t.t('rightSidebar.changeCwdTitle'),
        message: reason instanceof Error ? reason.message : String(reason),
      })
    }
  }

  const home = (): void => {
    if (busy || !cwd) return
    newChat(profile)
    workspace.draft.set({ profile, cwd: null })
  }
  return { profile, busy, cwd, local, change, home }
}

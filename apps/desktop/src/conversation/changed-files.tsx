import type { FileEdit } from '@hermes/wire'
import { useContext } from 'react'
import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import { ThreadSession } from './thread-session'

export const ChangedFiles = ({ edits }: { readonly edits: readonly FileEdit[] }) => {
  const { workspace, t, backends } = useServices()
  const tab = useChatTab()
  const live = useContext(ThreadSession)
  const cwd = live?.transcript.get().header?.cwd ?? live?.initialCwd
  const local =
    cwd &&
    backends.connection === 'local' &&
    tab.route.kind === 'session' &&
    (tab.route.owner === null || tab.route.owner.connection === 'local')
  const review = (path: string | null) => {
    if (!local) return
    workspace.tabs.select(tab)
    if (workspace.tabs.active.get() !== tab) return
    workspace.reviewTurns.reveal.set({ tab: tab.key, cwd, path })
    workspace.sidebar.set('review')
  }
  return (
    <div className="changed-files" data-slot="aui_changed-files">
      <header>
        <span>{t.t('assistant.thread.filesChanged', { count: edits.length })}</span>
        {local && edits.some(edit => edit.host_path) && (
          <button type="button" onClick={() => review(null)}>
            {t.t('assistant.thread.reviewChanges')}
          </button>
        )}
      </header>
      <div>
        {edits.map(edit => (
          <button
            type="button"
            key={JSON.stringify([edit.host_path, edit.path])}
            disabled={!local || !edit.host_path}
            title={edit.path}
            onClick={() => review(edit.path)}
          >
            <Codicon name="file-text" size="0.875rem" />
            <span>{edit.path.split(/[\\/]/).at(-1)}</span>
            <b>+{edit.added}</b>
            <b>−{edit.removed}</b>
          </button>
        ))}
      </div>
    </div>
  )
}

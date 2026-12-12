import { createContext, useEffect } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { LiveSession } from '../session/live'
import { Codicon } from '../ui/icon'
import type { DocumentSource } from './documents'

export const AssistantMessage = createContext<string | null>(null)

export const ArtifactCard = ({
  chat,
  message,
  offset,
  source,
  live,
}: {
  readonly chat: LiveSession
  readonly message: string
  readonly offset: number
  readonly source: DocumentSource
  readonly live: boolean
}) => {
  const { workspace, t } = useServices()
  const shelf = workspace.artifacts(chat)
  const count = useStore(shelf.documents, values => values.get(source.key)?.length ?? 0)
  useEffect(() => {
    if (live) return
    return shelf.register({ source, message, offset })
  }, [shelf, source, message, offset, live])
  const label = t.t(`artifactCard.kind.${source.kind}`)
  return (
    <button
      type="button"
      className="artifact-card"
      disabled={live}
      data-slot="aui_artifact-card"
      onClick={() => {
        shelf.open(source)
        workspace.sidebar.set('files')
      }}
    >
      <Codicon name={source.kind === 'html' ? 'browser' : source.kind === 'svg' ? 'symbol-color' : 'code'} />
      <span>
        <strong>{source.title}</strong>
        <small>
          {live ? t.t('artifactCard.generating', { lines: source.content.split('\n').length }) : label}
          {!live && count > 1 && ' · ' + t.t('artifactCard.versionBadge', { count })}
        </small>
      </span>
      {!live && <span>{t.t('artifactCard.open')}</span>}
    </button>
  )
}

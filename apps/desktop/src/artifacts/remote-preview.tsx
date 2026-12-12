import { useEffect, useMemo, useState } from 'react'
import { useServices } from '../app/services'
import { PreviewMarkdown } from '../conversation/markdown'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import type { LibraryItem } from './library'
import { readRemote, remotePreview } from './remote'

export const RemotePreview = ({ item }: { readonly item: LibraryItem }) => {
  const { backends, t } = useServices()
  const [source, setSource] = useState(false)
  const { chat, identity, message, value } = item
  const content = useMemo(
    () =>
      createResource(async () =>
        remotePreview(await readRemote(backends, { chat, identity, message, value })),
      ),
    [backends, chat, identity, message, value],
  )
  const state = useStore(content.state)
  useEffect(() => {
    void content.load(item.key)
  }, [content, item.key])
  const file = state.value
  return (
    <div className="workspace-source">
      {state.status === 'failed' ? (
        <>
          <p role="alert">
            {state.error instanceof Error
              ? state.error.message
              : t.t('rightSidebar.couldNotPreview', { path: item.value })}
          </p>
          <button type="button" onClick={() => void content.load(item.key)}>
            {t.t('common.retry')}
          </button>
        </>
      ) : !file ? (
        t.t('preview.loading')
      ) : file.kind === 'text' ? (
        <>
          {file.truncated && <p>{t.t('preview.truncated')}</p>}
          {file.markdown && (
            <button type="button" onClick={() => setSource(!source)}>
              {t.t(source ? 'preview.renderedPreview' : 'preview.source')}
            </button>
          )}
          {file.markdown && !source ? <PreviewMarkdown text={file.text} /> : <pre>{file.text}</pre>}
        </>
      ) : file.kind === 'image' ? (
        <img src={file.src} alt={item.label} />
      ) : file.kind === 'audio' ? (
        <audio controls src={file.src} />
      ) : file.kind === 'video' ? (
        <video controls src={file.src} />
      ) : (
        t.t('preview.binaryTitle')
      )}
    </div>
  )
}

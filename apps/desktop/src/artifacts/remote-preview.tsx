import { useEffect, useMemo, useState } from 'react'
import { useServices } from '../app/services'
import { PreviewMarkdown } from '../conversation/markdown'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import type { LibraryItem } from './library'
import { readRemote, remotePreview } from './remote'
import { Diagram } from './embeds'

export const RemotePreview = ({ item }: { readonly item: LibraryItem }) => {
  const { backends, t } = useServices()
  const { chat, identity, message, value, source } = item
  const content = useMemo(
    () =>
      createResource(async () =>
        remotePreview(await readRemote(backends, { chat, identity, message, value, source })),
      ),
    [backends, chat, identity, message, value, source],
  )
  const state = useStore(content.state)
  useEffect(() => {
    void content.load(item.key)
  }, [content, item.key])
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
      ) : !state.value ? (
        t.t('preview.loading')
      ) : (
        <RemoteFileContent file={state.value} name={item.label} />
      )}
    </div>
  )
}

export const RemoteFileContent = ({
  file,
  name,
}: {
  readonly file: ReturnType<typeof remotePreview>
  readonly name: string
}) => {
  const { t } = useServices()
  const [source, setSource] = useState(false)
  const diagram = file.kind === 'text' && !file.truncated && /\.(?:mmd|mermaid)$/i.test(name)
  return file.kind === 'text' ? (
    <>
      {file.truncated && <p>{t.t('preview.truncated')}</p>}
      {(file.markdown || diagram) && (
        <button type="button" onClick={() => setSource(!source)}>
          {t.t(source ? 'preview.renderedPreview' : 'preview.source')}
        </button>
      )}
      {file.markdown && !source ? (
        <PreviewMarkdown text={file.text} />
      ) : diagram && !source ? (
        <Diagram key={file.text} code={file.text} fallback={<pre>{file.text}</pre>} />
      ) : (
        <pre>{file.text}</pre>
      )}
    </>
  ) : file.kind === 'image' ? (
    <img src={file.src} alt={name} />
  ) : file.kind === 'audio' ? (
    <audio controls src={file.src} />
  ) : file.kind === 'video' ? (
    <video controls src={file.src} />
  ) : (
    t.t('preview.binaryTitle')
  )
}

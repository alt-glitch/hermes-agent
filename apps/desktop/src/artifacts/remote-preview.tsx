import { useEffect, useMemo, useState } from 'react'
import { useServices } from '../app/services'
import { PreviewMarkdown } from '../conversation/markdown'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { unwrap, watchPath } from '../workspace/watch'
import { PdfPreview } from '../workspace/pdf-preview'
import { localPath, type LibraryItem } from './library'
import { readRemote, remotePreview } from './remote'
import { Diagram } from './embeds'

/** Inline Markdown and gateway files share the same read-only preview.
 * Only a verified local host file can acquire a filesystem watch. */
export const DeliveredPreview = ({
  item,
  markdownSource,
}: {
  readonly item: LibraryItem
  readonly markdownSource?: boolean
}) => {
  const { bridge, backends, t } = useServices()
  const path = localPath(item)
  const { chat, identity, message, value, source, reader, lifetime } = item
  const content = useMemo(
    () =>
      createResource<ReturnType<typeof remotePreview>>(async () => {
        if (path === null)
          return remotePreview(
            await readRemote(backends, { chat, identity, message, value, source, reader, lifetime }),
          )
        const file = unwrap(await bridge.invoke('fs.readText', { path }))
        if (file.mime === 'application/pdf')
          return { kind: 'pdf', src: unwrap(await bridge.invoke('fs.readDataUrl', { path })).dataUrl }
        if (file.binary) return { kind: 'binary' }
        return { kind: 'text', markdown: true, text: file.text, truncated: file.truncated }
      }),
    [bridge, path, backends, chat, identity, message, value, source, reader, lifetime],
  )
  const state = useStore(content.state)
  useEffect(() => {
    const load = () => void content.load(item.key)
    if (path !== null) return watchPath(bridge, path, load)
    load()
    return undefined
  }, [bridge, path, content, item.key])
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
      ) : markdownSource !== undefined && state.value.kind === 'text' ? (
        <>
          {state.value.truncated && <p>{t.t('preview.truncated')}</p>}
          {markdownSource ? (
            <pre>
              <code>{state.value.text}</code>
            </pre>
          ) : (
            <PreviewMarkdown text={state.value.text} />
          )}
        </>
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
  ) : file.kind === 'pdf' ? (
    <PdfPreview dataUrl={file.src} name={name} />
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

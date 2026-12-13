import { previewDocument } from '@hermes/desktop-ipc'
import { useState } from 'react'
import { useServices } from '../app/services'
import { Highlighted } from '../conversation/markdown'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import { fileName, type DocumentSource, type Selection, type Shelf } from './documents'
import { sanitizeSvg } from './embeds'
import './documents.css'

/** The frame gets an opaque origin and no navigation, form, popup or download
 * privileges. A self-contained page can still run its own scripts. A graphic is
 * drawn inline after DOMPurify's svg profile (main's preview-artifact.tsx). */
const Rendered = ({ source }: { readonly source: DocumentSource }) => {
  if (source.kind === 'svg')
    return (
      <div
        className="grid h-full place-items-center overflow-auto bg-background p-4 [&_svg]:h-auto [&_svg]:max-h-full [&_svg]:w-auto [&_svg]:max-w-full"
        data-slot="svg-artifact"
        role="img"
        aria-label={source.title}
        dangerouslySetInnerHTML={{ __html: sanitizeSvg(source.content) }}
      />
    )
  return (
    <iframe
      title={source.title}
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
      allow="camera 'none'; microphone 'none'; geolocation 'none'; clipboard-read 'none'; clipboard-write 'none'"
      srcDoc={previewDocument(source.content)}
    />
  )
}

const save = async (bridge: ReturnType<typeof useServices>['bridge'], source: DocumentSource) => {
  const path = await bridge.invoke('dialog.save', { defaultName: fileName(source) })
  if (path) await bridge.invoke('file.write', { path, text: source.content })
}

export const DocumentPreview = ({
  shelf,
  selection,
}: {
  readonly shelf: Shelf
  readonly selection: Selection
}) => {
  const { t, bridge, markdown, workspace, toasts } = useServices()
  const versions = useStore(shelf.documents, byTitle => byTitle.get(selection.key))
  const [code, setCode] = useState(false)
  const index = versions?.findIndex(v => v.content === selection.content) ?? -1
  const current = index >= 0 ? index : (versions?.length ?? 0) - 1
  const source = versions?.[current]
  const files = () => shelf.selection.set(null)
  const close = () => {
    files()
    workspace.sidebar.set(null)
  }
  const open = (i: number) => {
    const version = versions?.[i]
    if (version) shelf.open(version)
  }
  const rendered = source?.kind !== 'code' && !code
  return (
    <div className="document-preview">
      <header className="workspace-heading">
        <button
          type="button"
          aria-label={t.t('features.chatItems.pane')}
          onClick={() => shelf.selection.set('items')}
        >
          <Codicon name="chevron-left" />
        </button>
        <span>{source?.title ?? t.t('artifactPreview.missingTitle')}</span>
        <button type="button" aria-label={t.t('rightSidebar.files')} onClick={files}>
          <Codicon name="files" />
        </button>
        <button type="button" aria-label={t.t('preview.closePane')} onClick={close}>
          <Codicon name="close" />
        </button>
      </header>
      {source && versions ? (
        <>
          <div className="document-toolbar">
            {source.kind !== 'code' && (
              <button type="button" onClick={() => setCode(!code)}>
                {t.t(code ? 'preview.renderedPreview' : 'preview.source')}
              </button>
            )}
            <button
              type="button"
              aria-label={t.t('artifactPreview.copyContent')}
              onClick={() => bridge.send('clipboard.writeText', { text: source.content })}
            >
              <Codicon name="copy" />
            </button>
            <button
              type="button"
              aria-label={t.t('artifactPreview.download')}
              onClick={() =>
                void save(bridge, source).catch((error: unknown) =>
                  toasts.show({
                    kind: 'error',
                    message: t.t('preview.saveFailed', {
                      message: error instanceof Error ? error.message : String(error),
                    }),
                  }),
                )
              }
            >
              <Codicon name="desktop-download" />
            </button>
            {source.kind === 'html' && (
              <button
                type="button"
                aria-label={t.t('artifactPreview.openInBrowser')}
                title={t.t('artifactPreview.openInBrowser')}
                onClick={() =>
                  void bridge
                    .invoke('fs.previewHtml', { html: source.content })
                    .catch(() =>
                      toasts.show({ kind: 'error', message: t.t('artifactPreview.openInBrowserFailed') }),
                    )
                }
              >
                <Codicon name="link-external" />
              </button>
            )}
            {versions.length > 1 && (
              <div className="document-versions">
                <button
                  type="button"
                  aria-label={t.t('artifactPreview.olderVersion')}
                  disabled={current === 0}
                  onClick={() => open(current - 1)}
                >
                  <Codicon name="chevron-left" />
                </button>
                <span>
                  {t.t('artifactPreview.versionOf', { current: current + 1, total: versions.length })}
                </span>
                <button
                  type="button"
                  aria-label={t.t('artifactPreview.newerVersion')}
                  disabled={current === versions.length - 1}
                  onClick={() => open(current + 1)}
                >
                  <Codicon name="chevron-right" />
                </button>
                {current < versions.length - 2 && (
                  <button type="button" onClick={() => open(versions.length - 1)}>
                    {t.t('artifactPreview.latest')}
                  </button>
                )}
              </div>
            )}
          </div>
          {rendered ? (
            <Rendered source={source} />
          ) : (
            <div className="workspace-source">
              <Highlighted
                key={source.content}
                code={source.content}
                language={source.kind === 'svg' ? 'xml' : source.language}
                highlighter={markdown.highlighter}
              />
            </div>
          )}
        </>
      ) : (
        <p>{t.t('artifactPreview.missingBody')}</p>
      )}
    </div>
  )
}

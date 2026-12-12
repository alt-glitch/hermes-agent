import type { Bridge, DataUrlFile, TextPreview } from '@hermes/desktop-ipc'
import { isProfileId } from '@hermes/desktop-ipc'
import { lazy, Suspense, useCallback, useMemo, useState } from 'react'
import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { Markdown, Highlighted } from '../conversation/markdown'
import { Diagram } from '../artifacts/embeds'
import { Codicon } from '../ui/icon'
import { leaf } from './state'
import { unwrap, useWatch } from './watch'

const CodeEditor = lazy(async () => ({ default: (await import('../ui/code-editor')).CodeEditor }))

type Preview = { kind: 'text'; file: TextPreview } | { kind: 'media'; file: DataUrlFile }

const read = async (bridge: Bridge, path: string, profile: string): Promise<Preview> => {
  const file = unwrap(
    await bridge.invoke('fs.readText', { path, ...(isProfileId(profile) ? { profile } : {}) }),
  )
  if (/^(image|video|audio)\//.test(file.mime))
    return { kind: 'media', file: unwrap(await bridge.invoke('fs.readDataUrl', { path })) }
  return { kind: 'text', file }
}

const Media = ({ file }: { readonly file: DataUrlFile }) => {
  if (file.mime.startsWith('image/')) return <img src={file.dataUrl} alt={file.name} />
  if (file.mime.startsWith('audio/')) return <audio controls src={file.dataUrl} />
  return <video controls src={file.dataUrl} />
}

export const FilePreview = ({
  path,
  profile,
  close,
}: {
  readonly path: string
  readonly profile: string
  readonly close: () => void
}) => {
  const {
    bridge,
    workspace: { edits },
    t,
    markdown,
    toasts,
  } = useServices()
  const [source, setSource] = useState(false)
  const content = useMemo(
    () => createResource((file: string) => read(bridge, file, profile)),
    [bridge, profile],
  )
  const result = useStore(content.state)
  const reload = useCallback(() => {
    void content.load(path)
  }, [content, path])
  useWatch(bridge, path, reload)
  const preview = result.scope === path ? result.value : null
  // Main expands ~ and dot segments while retaining the name of a symlink.
  // A relative delivery and the same workspace file must share one draft.
  const target = preview?.file.path ?? path
  const key = edits.key(profile, target)
  const edit = useStore(edits.drafts, values => values.get(key))
  const file = preview?.kind === 'text' ? preview.file : null
  const name = leaf(path)
  const diagram = file && !file.truncated && !file.binary && /\.(?:mmd|mermaid)$/i.test(name)
  const editable =
    result.status === 'ready' && file && !file.truncated && !file.binary && !file.text.includes('\uFFFD')
  const recovery = !edit && result.status === 'ready' && file?.recovery
  const changed =
    edit?.state === 'editing' && result.status === 'ready' && (!editable || edit.original !== file.text)
  const save = async (force = false) => {
    try {
      await edits.save(key, async current => {
        const response = await bridge.invoke('fs.writeText', {
          path: target,
          ...(isProfileId(profile) ? { profile } : {}),
          text: current.text,
          expected: force ? (current.observed ?? current.original) : current.original,
        })
        if (!response.ok && response.error.kind === 'changed') {
          const latest = unwrap(await bridge.invoke('fs.readText', { path: target }))
          if (latest.binary || latest.truncated || latest.text.includes('\uFFFD'))
            throw new Error(response.error.message)
          return latest.text
        }
        unwrap(response)
        reload()
        return null
      })
    } catch (error) {
      toasts.show({
        kind: 'error',
        message: t.t('preview.saveFailed', {
          message: error instanceof Error ? error.message : String(error),
        }),
      })
    }
  }
  const discard = () => {
    edits.write(key, null)
    reload()
  }
  const action = edit?.state === 'conflict' ? t.t('preview.overwrite') : t.t('common.save')
  const dirty = edit !== undefined && edit.text !== edit.original
  return (
    <div className="workspace-preview">
      <header className="workspace-heading">
        <span title={path}>
          {dirty ? '• ' : ''}
          {name}
        </span>
        {edit ? (
          <>
            <button type="button" disabled={edit.state === 'saving'} onClick={discard}>
              {edit.state === 'conflict' ? t.t('preview.discardReload') : t.t('common.cancel')}
            </button>
            <button
              type="button"
              disabled={edit.state === 'saving' || !dirty}
              onClick={() => void save(edit.state === 'conflict')}
            >
              {action}
            </button>
          </>
        ) : (
          <>
            {(file?.mime === 'text/markdown' || diagram) && (
              <button type="button" onClick={() => setSource(value => !value)}>
                {source ? t.t('preview.renderedPreview') : t.t('preview.source')}
              </button>
            )}
            {editable && (
              <button
                type="button"
                onClick={() => edits.write(key, { original: file.text, text: file.text, state: 'editing' })}
              >
                {t.t('preview.edit')}
              </button>
            )}
          </>
        )}
        <button type="button" aria-label={t.t('preview.closePane')} onClick={close}>
          <Codicon name="close" />
        </button>
      </header>
      {recovery && (
        <div className="workspace-recovery" role="status">
          <span>Recovery copy · {new Date(recovery.modified).toLocaleString()}</span>
          <div>
            {editable && (
              <button
                type="button"
                onClick={() =>
                  edits.write(key, { state: 'editing', original: file.text, text: recovery.text })
                }
              >
                Review copy
              </button>
            )}
            <button
              type="button"
              title={recovery.path}
              onClick={() => bridge.send('shell.reveal', { path: recovery.path })}
            >
              Show in folder
            </button>
          </div>
        </div>
      )}
      {edit?.state === 'conflict' && <p role="alert">{t.t('preview.diskChangedBody')}</p>}
      {changed && <p role="alert">{t.t('preview.diskChangedTitle')}</p>}
      {edit && result.status === 'failed' && (
        <p role="alert">{t.t('rightSidebar.couldNotPreview', { path })}</p>
      )}
      {edit ? (
        <Suspense fallback={t.t('preview.loading')}>
          <CodeEditor
            key={key}
            filename={name}
            value={edit.text}
            onChange={text => edits.change(key, text)}
            readOnly={false}
            onSave={() => void save()}
          />
        </Suspense>
      ) : (
        <div className="workspace-source">
          {result.status === 'failed' ? (
            <p role="alert">{t.t('rightSidebar.couldNotPreview', { path })}</p>
          ) : !preview ? (
            t.t('preview.loading')
          ) : preview.kind === 'media' ? (
            <Media file={preview.file} />
          ) : preview.file.binary ? (
            t.t('preview.binaryTitle')
          ) : (
            <>
              {preview.file.truncated && <p>{t.t('preview.truncated')}</p>}
              {preview.file.mime === 'text/markdown' && !source ? (
                <Markdown live={false} text={preview.file.text} />
              ) : diagram && !source ? (
                <Diagram
                  key={preview.file.text}
                  code={preview.file.text}
                  fallback={<pre>{preview.file.text}</pre>}
                />
              ) : (
                <Highlighted
                  key={preview.file.text}
                  code={preview.file.text}
                  highlighter={markdown.highlighter}
                  language={name.split('.').at(-1) ?? 'text'}
                />
              )}
            </>
          )}
        </div>
      )}
    </div>
  )
}

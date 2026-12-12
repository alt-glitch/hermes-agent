/** A directory on the selected gateway. Paths are relative to one chat's
 * workspace and travel only over its profile client, never to native fs IPC. */
import type { SessionId } from '@hermes/wire'
import { useEffect, useMemo, useState } from 'react'
import { useServices } from '../app/services'
import { remotePreview } from '../artifacts/remote'
import { RemoteFileContent } from '../artifacts/remote-preview'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import { leaf } from './state'

interface Workspace {
  readonly profile: string
  readonly session: SessionId
  readonly cwd: string
}

interface Selection {
  readonly source: string
  readonly path: string
}

const Preview = ({
  profile,
  session,
  cwd,
  path,
  source,
  close,
}: Workspace & Selection & { readonly close: () => void }) => {
  const { backends, t } = useServices()
  const content = useMemo(
    () =>
      createResource(async () => {
        const client = await backends.client(profile)
        const file = await client.call('files.preview', { session, cwd, path, source })
        return { body: remotePreview(file), download: 'data:application/octet-stream;base64,' + file.data }
      }),
    [backends, profile, session, cwd, path, source],
  )
  const state = useStore(content.state)
  useEffect(() => {
    void content.load(path)
  }, [content, path])
  const name = leaf(path)
  return (
    <div className="workspace-preview">
      <header className="workspace-heading">
        <span title={path}>{name}</span>
        {state.status === 'ready' && (
          <a
            href={state.value.download}
            download={name}
            aria-label={t.t('fileMenu.download')}
            title={t.t('fileMenu.download')}
          >
            <Codicon name="cloud-download" />
          </a>
        )}
        <button type="button" aria-label={t.t('preview.closePane')} onClick={close}>
          <Codicon name="close" />
        </button>
      </header>
      <div className="workspace-source">
        {state.status === 'failed' ? (
          <>
            <p role="alert">
              {state.error instanceof Error
                ? state.error.message
                : t.t('rightSidebar.couldNotPreview', { path })}
            </p>
            <button type="button" onClick={() => void content.load(path)}>
              {t.t('common.retry')}
            </button>
          </>
        ) : state.value ? (
          <RemoteFileContent name={name} file={state.value.body} />
        ) : (
          t.t('preview.loading')
        )}
      </div>
    </div>
  )
}

interface FolderProps extends Workspace {
  readonly path: string
  readonly source: string | null
  readonly after?: string
  readonly open: (file: Selection) => void
}

const Folder = ({ profile, session, cwd, path, source, after, open }: FolderProps) => {
  const { backends, t } = useServices()
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const [more, setMore] = useState(false)
  const listing = useMemo(
    () =>
      createResource(async () => {
        const client = await backends.client(profile)
        return client.call('files.list', { session, cwd, path, source, after: after ?? null })
      }),
    [backends, profile, session, cwd, path, source, after],
  )
  const state = useStore(listing.state)
  useEffect(() => {
    void listing.load(path)
  }, [listing, path])
  if (state.status === 'failed')
    return (
      <>
        <p role="alert">
          {t.t('rightSidebar.unreadableBody', {
            error: state.error instanceof Error ? state.error.message : t.t('common.error'),
          })}
        </p>
        <button type="button" onClick={() => void listing.load(path)}>
          {t.t('common.retry')}
        </button>
      </>
    )
  if (!state.value) return <p>{t.t('rightSidebar.loadingTree')}</p>
  const { entries, source: origin } = state.value
  const last = entries.at(-1)?.name
  const nested = { profile, session, cwd, source: origin, open }
  return (
    <>
      {!entries.length && !after && <p>{t.t('rightSidebar.emptyBody')}</p>}
      {entries.map(entry => {
        const relative = path ? path + '/' + entry.name : entry.name
        const shown = expanded.has(entry.name)
        return (
          <div key={entry.name}>
            <button
              type="button"
              className="workspace-entry"
              title={relative}
              aria-expanded={entry.directory ? shown : undefined}
              onClick={() => {
                if (!entry.directory) return open({ source: origin, path: relative })
                const next = new Set(expanded)
                if (shown) next.delete(entry.name)
                else next.add(entry.name)
                setExpanded(next)
              }}
            >
              {entry.directory && <Codicon name={shown ? 'chevron-down' : 'chevron-right'} />}
              <Codicon name={entry.directory ? (shown ? 'folder-opened' : 'folder') : 'file'} />
              <span>{entry.name}</span>
            </button>
            {shown && (
              <div className="workspace-remote-children">
                <Folder {...nested} path={relative} />
              </div>
            )}
          </div>
        )
      })}
      {state.value.more &&
        last &&
        (more ? (
          <Folder {...nested} path={path} after={last} />
        ) : (
          <button type="button" onClick={() => setMore(true)}>
            {t.t('sidebar.loadMore')}
          </button>
        ))}
    </>
  )
}

export const RemoteFiles = (workspace: Workspace) => {
  const { t } = useServices()
  const [file, preview] = useState<Selection | null>(null)
  const [revision, refresh] = useState(0)
  return (
    <>
      <header className="workspace-heading">
        <span title={workspace.cwd}>{leaf(workspace.cwd)}</span>
        <button
          type="button"
          aria-label={t.t('rightSidebar.refreshTree')}
          onClick={() => {
            preview(null)
            refresh(n => n + 1)
          }}
        >
          <Codicon name="refresh" />
        </button>
      </header>
      <div className="workspace-tree workspace-remote" aria-label={t.t('rightSidebar.files')}>
        <Folder key={revision} {...workspace} path="" source={null} open={preview} />
      </div>
      {file && <Preview key={file.path} {...workspace} {...file} close={() => preview(null)} />}
    </>
  )
}

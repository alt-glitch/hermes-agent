/** A directory on the selected gateway. Paths are relative to one chat's
 * workspace and travel only over its profile client, never to native fs IPC. */
import { RpcError, type SessionId, type WorkspaceBrowse, type WireClient } from '@hermes/wire'
import { ContextMenu } from 'radix-ui'
import { useEffect, useMemo, useState } from 'react'
import { useServices } from '../app/services'
import { saveFile, saveWithFeedback } from '../artifacts/download'
import { remotePreview } from '../artifacts/remote'
import { RemoteFileContent } from '../artifacts/remote-preview'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import { leaf } from './state'
import { FileTabList } from './file-previews'
import { fileStrip } from './file-tabs'
import { gatewayPath } from './remote-tabs'
import { RenameDialog } from './rename-dialog'

interface Workspace {
  readonly profile: string
  readonly session: SessionId
  readonly cwd: string
}

interface Selection {
  readonly source: string
  readonly path: string
}

interface Rename extends Selection {
  readonly version: string
  readonly name: string
  readonly client: WireClient
}

const Preview = ({
  profile,
  session,
  cwd,
  path,
  source,
  close,
}: Workspace & Selection & { readonly close: () => void }) => {
  const services = useServices()
  const { backends, t } = services
  const content = useMemo(
    () =>
      createResource(async () => {
        const client = await backends.client(profile)
        const file = await client.call('files.preview', { session, cwd, path, source })
        return { body: remotePreview(file), inline: file.data }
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
          <button
            type="button"
            aria-label={t.t('fileMenu.download')}
            title={t.t('fileMenu.download')}
            onClick={() => {
              if (!backends.attached(profile).get()) return
              void saveWithFeedback(services, name, () =>
                saveFile(services, profile, name, { inline: state.value.inline }),
              )
            }}
          >
            <Codicon name="cloud-download" />
          </button>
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
  readonly rename: (entry: Rename) => void
  readonly expanded: ReadonlySet<string>
  readonly setExpanded: (folders: ReadonlySet<string>) => void
}

const Folder = ({
  profile,
  session,
  cwd,
  path,
  source,
  after,
  open,
  rename,
  expanded,
  setExpanded,
}: FolderProps) => {
  const services = useServices()
  const { backends, t, bridge } = services
  const [more, setMore] = useState(false)
  const listing = useMemo(
    () =>
      createResource(async () => {
        const client = await backends.client(profile)
        const query = { session, cwd, path, source, after: after ?? null }
        const page = await client
          .call('files.browse', query)
          .catch(async (error: unknown): Promise<WorkspaceBrowse> => {
            // Older gateways support previews only. Never downgrade a policy or ownership refusal.
            if (!(error instanceof RpcError && error.kind === 'method_not_found')) throw error
            return { ...(await client.call('files.list', query)), versions: {}, can_rename: false }
          })
        return { ...page, client }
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
  const { entries, source: origin, versions, can_rename, client } = state.value
  const last = entries.at(-1)?.name
  const nested = { profile, session, cwd, source: origin, open, rename, expanded, setExpanded }
  return (
    <>
      {!entries.length && !after && <p>{t.t('rightSidebar.emptyBody')}</p>}
      {entries.map(entry => {
        const relative = path ? path + '/' + entry.name : entry.name
        const shown = entry.directory && expanded.has(relative)
        const version = versions[entry.name]
        const edit =
          can_rename && typeof version === 'string'
            ? () => rename({ client, source: origin, path: relative, name: entry.name, version })
            : null
        return (
          <div key={entry.name}>
            <ContextMenu.Root>
              <ContextMenu.Trigger asChild>
                <button
                  type="button"
                  className="workspace-entry"
                  title={relative}
                  aria-expanded={entry.directory ? shown : undefined}
                  onKeyDown={event => {
                    if (event.key !== 'F2' || !edit) return
                    event.preventDefault()
                    event.stopPropagation()
                    edit()
                  }}
                  onClick={() => {
                    if (!entry.directory) return open({ source: origin, path: relative })
                    const next = new Set(expanded)
                    if (shown) next.delete(relative)
                    else next.add(relative)
                    setExpanded(next)
                  }}
                >
                  {entry.directory && <Codicon name={shown ? 'chevron-down' : 'chevron-right'} />}
                  <Codicon name={entry.directory ? (shown ? 'folder-opened' : 'folder') : 'file'} />
                  <span>{entry.name}</span>
                </button>
              </ContextMenu.Trigger>
              <ContextMenu.Portal>
                <ContextMenu.Content className="menu menu-panel">
                  {edit && (
                    <ContextMenu.Item className="menu-item" onSelect={edit}>
                      {t.t('fileMenu.rename')}
                    </ContextMenu.Item>
                  )}
                  <ContextMenu.Item
                    className="menu-item"
                    onSelect={() => bridge.send('clipboard.writeText', { text: gatewayPath(cwd, relative) })}
                  >
                    {t.t('fileMenu.copyPath')}
                  </ContextMenu.Item>
                  <ContextMenu.Item
                    className="menu-item"
                    onSelect={() => bridge.send('clipboard.writeText', { text: relative })}
                  >
                    {t.t('fileMenu.copyRelativePath')}
                  </ContextMenu.Item>
                  {!entry.directory && typeof version === 'string' && (
                    <ContextMenu.Item
                      className="menu-item"
                      onSelect={() => {
                        void saveWithFeedback(services, entry.name, () =>
                          saveFile(services, profile, entry.name, {
                            version,
                            read: (owner, offset) =>
                              owner.call('files.download', {
                                session,
                                cwd,
                                path: relative,
                                source: origin,
                                version,
                                offset,
                              }),
                          }),
                        )
                      }}
                    >
                      {t.t('fileMenu.download')}
                    </ContextMenu.Item>
                  )}
                </ContextMenu.Content>
              </ContextMenu.Portal>
            </ContextMenu.Root>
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
  const {
    t,
    workspace: { tabs: chats, remoteTabs },
  } = useServices()
  const chat = useStore(chats.active)
  const group = remoteTabs(chat, workspace.cwd)
  const { files, source } = group
  const { tabs, active } = fileStrip(useStore(files.state), chat)
  const preview = (item: Selection) => {
    if (group.source !== item.source) {
      files.forget(chat)
      group.source = item.source
    }
    files.open(chat, item.path)
  }
  const close = (paths: readonly string[]) => files.close(chat, new Set(paths))
  const [tree, refresh] = useState<{ revision: number; source: string | null }>({ revision: 0, source: null })
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const [renaming, rename] = useState<Rename | null>(null)
  return (
    <>
      <header className="workspace-heading">
        <span title={workspace.cwd}>{leaf(workspace.cwd)}</span>
        <button
          type="button"
          aria-label={t.t('rightSidebar.refreshTree')}
          onClick={() => {
            files.forget(chat)
            setExpanded(new Set())
            refresh(old => ({ revision: old.revision + 1, source: null }))
          }}
        >
          <Codicon name="refresh" />
        </button>
      </header>
      <div className="workspace-tree workspace-remote" aria-label={t.t('rightSidebar.files')}>
        <Folder
          key={tree.revision}
          {...workspace}
          path=""
          source={tree.source}
          open={preview}
          rename={rename}
          expanded={expanded}
          setExpanded={setExpanded}
        />
      </div>
      {renaming && (
        <RenameDialog
          initial={renaming.name}
          close={() => rename(null)}
          rename={async name => {
            if (!group.current() || chats.active.get() !== chat) return
            const { path, source: origin, version, client } = renaming
            const result = await client.call('files.rename', {
              session: workspace.session,
              cwd: workspace.cwd,
              path,
              source: origin,
              version,
              name,
            })
            if (!group.current()) return
            const next = path.slice(0, -renaming.name.length) + result.name
            if (group.source === origin) files.moved(workspace.profile, path, next)
            if (result.directory) {
              setExpanded(
                new Set(
                  [...expanded].map(item =>
                    item === path || item.startsWith(path + '/') ? next + item.slice(path.length) : item,
                  ),
                ),
              )
            }
            refresh(old => ({ revision: old.revision + 1, source: origin }))
          }}
        />
      )}
      {active && source && (
        <>
          <FileTabList tabs={tabs} active={active} open={path => files.open(chat, path)} close={close} />
          <Preview
            key={source + '\0' + active.path}
            {...workspace}
            path={active.path}
            source={source}
            close={() => close([active.path])}
          />
        </>
      )}
    </>
  )
}

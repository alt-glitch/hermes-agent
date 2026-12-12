/** No native path or dialog crosses the machine boundary. A folder page is
 * scoped to the profile, conversation and gateway's observed directory. */
import { composing } from '../core/ime'
import type { FolderPage, SessionId, WireClient } from '@hermes/wire'
import { useEffect, useMemo, useState } from 'react'
import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { DialogFrame } from '../menus/dialogs'
import { Codicon } from '../ui/icon'

interface Props {
  readonly profile: string
  readonly session: SessionId | null
  readonly cwd: string | null
  readonly close: () => void
  readonly choose: (folder: FolderPage) => Promise<boolean>
}

export const RemoteFolderPicker = ({ profile, session, cwd, close, choose }: Props) => {
  const { t, backends } = useServices()
  const connected = useStore(backends.attached(profile))
  const [name, setName] = useState<string | null>(null)
  const [writing, setWriting] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const listing = useMemo(
    () =>
      createResource(async path => {
        const client = await backends.client(profile)
        return client.call('folders.list', { path: path || null, session })
      }),
    [backends, profile, session],
  )
  const state = useStore(listing.state)
  const page = state.value
  const waiting = writing || state.status === 'loading'
  const browse = (path: string | null) => {
    setName(null)
    setFailure(null)
    void listing.load(path ?? '')
  }
  useEffect(() => {
    void listing.load(cwd ?? '')
  }, [listing, cwd])
  const perform = async (operation: (client: WireClient, current: FolderPage) => Promise<void>) => {
    if (!page || waiting || !connected) return
    setWriting(true)
    setFailure(null)
    try {
      await operation(await backends.client(profile), page)
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally {
      setWriting(false)
    }
  }
  const more = () =>
    perform(async (client, current) => {
      const { path, source, folders } = current
      const next = await client.call('folders.list', { path, source, after: folders.at(-1) ?? null, session })
      listing.push(state.scope ?? path, { ...next, folders: [...folders, ...next.folders] })
    })
  const create = () =>
    perform(async (client, { path, source }) => {
      if (!name?.trim() || name.startsWith('.') || /[\\/:]/.test(name)) {
        setFailure(t.t('rightSidebar.remotePickerInvalidFolderName'))
        return
      }
      const child = await client.call('folders.create', { path, source, name, session })
      browse(child.path)
    })
  const select = () =>
    perform(async (client, selected) => {
      // A running chat verifies this in sessions.update. A draft has no session yet.
      if (!session) await client.call('folders.list', { path: selected.path, source: selected.source })
      if (await choose(selected)) close()
    })
  const cancel = () => {
    if (writing) return
    if (name === null) close()
    else {
      setName(null)
      setFailure(null)
    }
  }
  const problem = !connected
    ? t.t('shell.gatewayMenu.offline')
    : (failure ?? (state.status === 'failed' ? String(state.error) : null))
  return (
    <DialogFrame
      open
      onOpenChange={open => {
        if (!open) cancel()
      }}
      title={t.t('rightSidebar.remotePickerTitle')}
      description={t.t('rightSidebar.remotePickerDescription')}
    >
      <div className="remote-picker" aria-busy={waiting}>
        <header>
          <button
            type="button"
            aria-label={t.t('sidebar.projects.home')}
            disabled={waiting}
            onClick={() => browse(null)}
          >
            <Codicon name="home" />
          </button>
          {page?.parent && (
            <button
              type="button"
              aria-label={page.parent}
              disabled={waiting}
              onClick={() => browse(page.parent)}
            >
              <Codicon name="arrow-up" />
            </button>
          )}
          <span title={page?.path}>{page?.path ?? state.scope}</span>
          <button
            type="button"
            aria-label={t.t('rightSidebar.refreshTree')}
            disabled={waiting}
            onClick={() => browse(page?.path ?? state.scope)}
          >
            <Codicon name="refresh" />
          </button>
        </header>
        <div className="remote-picker-entries" key={page?.path}>
          {page?.folders.map(folder => (
            <button
              key={folder}
              type="button"
              disabled={waiting}
              onClick={() => browse(page.path + '/' + folder)}
            >
              <Codicon name="folder" />
              {folder}
            </button>
          ))}
          {page?.more && (
            <button type="button" disabled={waiting} onClick={() => void more()}>
              {t.t('sidebar.loadMore')}
            </button>
          )}
          {waiting && <p role="status">{t.t('common.loading')}</p>}
          {page?.folders.length === 0 && !waiting && <p>{t.t('rightSidebar.emptyBody')}</p>}
        </div>
        {problem && (
          <p role="alert" className="app-dialog-error">
            {problem}
          </p>
        )}
        {name !== null && (
          <input
            className="app-dialog-input"
            aria-label={t.t('rightSidebar.remotePickerFolderName')}
            placeholder={t.t('rightSidebar.remotePickerFolderName')}
            value={name}
            disabled={waiting}
            ref={node => {
              node?.focus()
            }}
            onChange={event => setName(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Enter' && !composing(event.nativeEvent)) void create()
            }}
          />
        )}
        <div className="app-dialog-footer">
          {page?.can_create && name === null && (
            <button
              type="button"
              className="app-dialog-button"
              disabled={waiting || !connected}
              onClick={() => setName('')}
            >
              {t.t('rightSidebar.remotePickerNewFolder')}
            </button>
          )}
          <button type="button" className="app-dialog-button" disabled={writing} onClick={cancel}>
            {t.t('common.cancel')}
          </button>
          <button
            type="button"
            className="app-dialog-button"
            data-variant="primary"
            disabled={waiting || !page || !connected}
            onClick={() => void (name === null ? select() : create())}
          >
            {t.t(name === null ? 'rightSidebar.remotePickerSelect' : 'rightSidebar.remotePickerCreateFolder')}
          </button>
        </div>
      </div>
    </DialogFrame>
  )
}

/** Browse the connected computer's coding-agent logs and resume a copy in the active profile. */

import type { ForeignSession, ForeignSource } from '@hermes/wire'
import { useEffect, useMemo, useRef, useState } from 'react'

import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { PreviewMarkdown } from '../conversation/markdown'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { openChat } from '../menus/session-actions'
import { OverlayFrame } from '../overlay/frame'
import { EmptyState, PanelAction, PanelEmpty, SearchField } from '../overlay/panel'
import { Button } from '../ui/button'
import { Codicon } from '../ui/icon'
import { SegmentedControl } from '../ui/segmented-control'
import { createLogList } from './logs'
import './session-import.css'

type SourceChoice = ForeignSource | 'all'

const SOURCES: readonly { readonly id: SourceChoice; readonly label: string | null }[] = [
  { id: 'all', label: null },
  { id: 'claude', label: 'Claude Code' },
  { id: 'codex', label: 'Codex' },
]

export const SessionImportPage = () => {
  const profile = useChatProfile()
  return <Browser key={profile} profile={profile} />
}

const Browser = ({ profile }: { readonly profile: string }) => {
  const { t, look, backends, chat, navigate } = useServices()
  const portal = useStore(look, value => value.shell === 'portal')
  const [source, setSource] = useState<ForeignSource | null>(null)
  const [query, setQuery] = useState('')
  const [selected, setSelected] = useState<string | null>(null)
  const logs = useMemo(
    () =>
      createLogList(async after =>
        (await backends.client(profile)).call('sessions.foreign.list', { source, after }),
      ),
    [backends, profile, source],
  )
  const page = useStore(logs.state)
  useEffect(() => void logs.load(), [logs])

  const current = page.rows.find(row => row.handle === selected)
  const needle = query.trim().toLocaleLowerCase()
  const visible = page.rows.filter(row =>
    [row.title, row.cwd, row.excerpt].some(value => value?.toLocaleLowerCase().includes(needle)),
  )
  const busy = page.status === 'loading' || page.status === 'idle'
  const preview = useMemo(
    () =>
      createResource(async handle =>
        (await backends.client(profile)).call('sessions.foreign.preview', { handle }),
      ),
    [backends, profile],
  )
  const result = useStore(preview.state)
  const handle = current?.handle
  useEffect(() => {
    if (handle) void preview.load(handle)
  }, [preview, handle])
  const refresh = () => {
    void logs.load(true)
    if (handle) void preview.load(handle)
  }
  return (
    <OverlayFrame
      actions={
        <Button
          aria-label={t.t('common.refresh')}
          disabled={busy}
          onClick={refresh}
          size="icon-titlebar"
          variant="ghost"
        >
          <Codicon name="refresh" />
        </Button>
      }
      onClose={() => navigate(chat.get())}
      closeLabel={t.t('common.close')}
      surface="elevated"
    >
      <section aria-label={t.t('sessionImport.title')} className="session-import">
        <header className="session-import-header">
          <h1>{t.t('sessionImport.title')}</h1>
          <p>{t.t('sessionImport.subtitle')}</p>
          <div className="session-import-facts">
            <span>
              <Codicon name="device-desktop" />
              {t.t('sessionImport.readingFrom')} {page.host ?? t.t('sessionImport.connectedComputer')}
            </span>
            <span>
              <Codicon name="account" />
              {t.t('sessionImport.destination')} {profile}
            </span>
          </div>
        </header>
        <div className="session-import-body" data-selected={!!current}>
          <aside className="session-import-sources">
            <div className="session-import-filter">
              <SegmentedControl
                onChange={id => {
                  setSelected(null)
                  setSource(id === 'all' ? null : id)
                }}
                options={SOURCES.map(option => ({
                  id: option.id,
                  label: option.label ?? t.t('sessionImport.all'),
                }))}
                value={source ?? 'all'}
              />
              {page.rows.length > 0 && (
                <SearchField label={t.t('sessionImport.search')} value={query} onChange={setQuery} />
              )}
            </div>
            <div className="session-import-list" key={source ?? 'all'}>
              {busy && !page.rows.length && <p role="status">{t.t('sessionImport.scanning')}</p>}
              {page.status === 'ready' && !visible.length && (
                <div className="session-import-empty">
                  <EmptyState
                    description={t.t(needle ? 'sessionImport.searchHelp' : 'sessionImport.emptyHelp')}
                    title={t.t(needle ? 'sessionImport.noMatches' : 'sessionImport.empty')}
                  />
                </div>
              )}
              {visible.map((row, index) => {
                const previous = visible[index - 1]
                const date = new Date(row.modified * 1000)
                const newDay =
                  !previous || new Date(previous.modified * 1000).toDateString() !== date.toDateString()
                return (
                  <div key={row.handle}>
                    {newDay && <p>{date.toLocaleDateString(t.locale, { month: 'short', day: 'numeric' })}</p>}
                    <button
                      className="session-import-row"
                      aria-pressed={row.handle === selected}
                      onClick={() => setSelected(row.handle)}
                      type="button"
                    >
                      <span>
                        <Codicon name="comment-discussion" />
                        {row.label}
                        <span>
                          {row.turn_count} {t.t('sessionImport.messages')}
                        </span>
                      </span>
                      <strong>{row.title}</strong>
                      <small>{row.cwd || row.excerpt}</small>
                    </button>
                  </div>
                )
              })}
              {page.unreadable > 0 && <p>{t.t('sessionImport.skipped')}</p>}
              {page.status === 'failed' ? (
                <div role="alert">
                  <EmptyState
                    title={t.t('sessionImport.scanError')}
                    description={t.t('sessionImport.scanHelp')}
                  />
                  <PanelAction icon="refresh" onClick={() => void logs.load()}>
                    {t.t('common.retry')}
                  </PanelAction>
                </div>
              ) : (
                page.next && (
                  <PanelAction icon="chevron-down" disabled={busy} onClick={() => void logs.load()}>
                    {t.t('sessionImport.more')}
                  </PanelAction>
                )
              )}
            </div>
          </aside>
          <main className="session-import-preview">
            {!current ? (
              portal ? (
                <div className="panel-empty">
                  <EmptyState
                    description={t.t('sessionImport.chooseHelp')}
                    title={t.t('sessionImport.choose')}
                  />
                </div>
              ) : (
                <PanelEmpty
                  description={t.t('sessionImport.chooseHelp')}
                  title={t.t('sessionImport.choose')}
                />
              )
            ) : (
              <>
                <header>
                  <button type="button" onClick={() => setSelected(null)}>
                    {t.t('common.back')}
                  </button>
                  <h2>{current.title}</h2>
                  <p>
                    {current.label} · {current.turn_count} {t.t('sessionImport.messages')}
                  </p>
                </header>
                <div className="session-import-history" aria-live="polite" key={current.handle}>
                  {result.scope !== current.handle || result.status === 'loading' ? (
                    <p role="status">{t.t('sessionImport.previewLoading')}</p>
                  ) : result.status === 'failed' ? (
                    <div role="alert">
                      <EmptyState
                        title={t.t('sessionImport.previewError')}
                        description={t.t('sessionImport.previewHelp')}
                      />
                      <PanelAction icon="refresh" onClick={() => void preview.load(current.handle)}>
                        {t.t('common.retry')}
                      </PanelAction>
                    </div>
                  ) : (
                    result.value && (
                      <>
                        {result.value.truncated && <p>{t.t('sessionImport.previewLimit')}</p>}
                        {result.value.messages.map((message, index) => (
                          <article key={index}>
                            <p>{message.role === 'user' ? t.t('sessionImport.you') : current.label}</p>
                            <PreviewMarkdown text={message.content} />
                          </article>
                        ))}
                      </>
                    )
                  )}
                </div>
                <ContinueChat
                  key={current.handle}
                  profile={profile}
                  row={current}
                  ready={result.scope === current.handle && result.status === 'ready'}
                  existing={result.scope === current.handle && !!result.value?.already_imported}
                />
              </>
            )}
          </main>
        </div>
      </section>
    </OverlayFrame>
  )
}

/** Finishing a copy after the user left its preview may refresh the list but must never navigate. */
const ContinueChat = ({
  profile,
  row,
  ready,
  existing,
}: {
  readonly profile: string
  readonly row: ForeignSession
  readonly ready: boolean
  readonly existing: boolean
}) => {
  const services = useServices()
  const { t } = services
  const [status, setStatus] = useState<'idle' | 'pending' | { readonly error: string }>('idle')
  const active = useRef(false)
  useEffect(() => {
    active.current = true
    return () => {
      active.current = false
    }
  }, [])
  const resume = async () => {
    setStatus('pending')
    try {
      const client = await services.backends.client(profile)
      const { session } = await client.call('sessions.foreign.import', { handle: row.handle })
      void services.sessions(profile).load(profile)
      if (active.current) openChat(services, { session, profile })
    } catch (cause) {
      if (active.current) setStatus({ error: cause instanceof Error ? cause.message : '' })
    }
  }
  return (
    <footer>
      <p>{t.t(existing ? 'sessionImport.snapshot' : 'sessionImport.copyNotice')}</p>
      <PanelAction
        icon="arrow-right"
        primary
        disabled={status === 'pending' || !ready}
        onClick={() => void resume()}
      >
        {t.t(
          status === 'pending'
            ? 'sessionImport.importing'
            : existing
              ? 'sessionImport.open'
              : 'sessionImport.continue',
        )}
      </PanelAction>
      {typeof status === 'object' && (
        <p role="alert">
          {t.t('sessionImport.importError')} {status.error}
        </p>
      )}
    </footer>
  )
}

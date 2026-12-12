/** The focused chat's files, links and versioned documents, alongside
 * schedules of its own profile. Nothing is fetched until the pane opens. */
import { useEffect, useMemo, useState } from 'react'
import { useServices } from '../app/services'
import { owner, refKey } from '../core/ids'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { jobState, jobTitle, STATE_LABEL } from '../cron/model'
import type { LiveSession } from '../session/live'
import { shownStatus } from '../transcript/view'
import { Codicon } from '../ui/icon'
import type { Shelf } from './documents'
import { ItemPreview, openWeb, Picture } from './item-preview'
import type { LibraryItem } from './library'
import './chat-items.css'
import './library.css'

const tabs = ['all', 'routines', 'artifacts', 'files', 'web'] as const
type Tab = (typeof tabs)[number]

interface Entry {
  readonly key: string
  readonly icon: string
  readonly title: string
  readonly meta: string
  readonly image?: LibraryItem | undefined
  readonly open: () => void
}

export const ChatItems = ({
  profile,
  live,
  shelf,
}: {
  readonly profile: string
  readonly live: LiveSession
  readonly shelf: Shelf
}) => {
  const services = useServices()
  const { workspace, backends, t, navigate } = services
  const [tab, setTab] = useState<Tab>('all')
  const [selected, select] = useState<string | null>(null)
  const ref = useMemo(
    () => ({ owner: owner(backends.connection, profile), sessionId: live.id }),
    [backends, live, profile],
  )
  const outputs = useMemo(
    () => createResource((_, signal) => workspace.library.chat(ref, signal)),
    [workspace, ref],
  )
  const routines = useMemo(
    () => createResource(async () => (await backends.client(profile)).call('cron.list')),
    [backends, profile],
  )
  const stored = useStore(outputs.state)
  const jobs = useStore(routines.state)
  const documents = useStore(shelf.documents)
  const last = useStore(live.transcript, value =>
    shownStatus(value).running ? null : (value.runs.at(-1)?.ids.at(-1) ?? ''),
  )
  useEffect(() => {
    if (last !== null || outputs.state.get().status === 'idle') void outputs.load(refKey(ref))
  }, [last, outputs, ref])
  useEffect(() => {
    void routines.load(profile)
  }, [routines, profile])

  const rows = stored.value ?? NONE
  const preview = rows.find(item => item.key === selected)
  const images = rows.filter(item => item.kind === 'image')
  const sections: Record<Exclude<Tab, 'all'>, Entry[]> = {
    routines: (jobs.value?.jobs ?? NONE).map(job => ({
      key: job.id,
      icon: 'clock',
      title: jobTitle(job),
      meta: job.schedule + ' · ' + t.t(STATE_LABEL[jobState(job)]),
      open: () => navigate({ kind: 'page', page: 'cron', query: { profile, job: job.id } }),
    })),
    artifacts: [],
    files: [],
    web: [],
  }
  for (const versions of documents.values()) {
    const source = versions.at(-1)
    if (source)
      sections.artifacts.unshift({
        key: source.key,
        icon: source.kind === 'code' ? 'code' : source.kind === 'html' ? 'browser' : 'symbol-color',
        title: source.title,
        meta:
          t.t(`artifactCard.kind.${source.kind}`) +
          ' · ' +
          t.t('features.chatItems.version', { version: versions.length }),
        open: () => shelf.open(source),
      })
  }
  for (const item of rows) {
    const web = item.kind === 'link'
    sections[web ? 'web' : 'files'].push({
      key: item.key,
      icon: web ? 'globe' : 'file-text',
      image: item.kind === 'image' ? item : undefined,
      title: item.label,
      meta: item.value.startsWith('data:') ? item.title : item.value,
      open: () => (web ? void openWeb(services, item) : select(item.key)),
    })
  }
  const label = (key: Tab) => (key === 'routines' ? t.t('cron.title') : t.t(`features.chatItems.tabs.${key}`))
  const count = Object.values(sections).reduce((sum, entries) => sum + entries.length, 0)
  const busy = stored.status === 'loading' || jobs.status === 'loading'
  return (
    <>
      <header className="workspace-heading">
        <span>{t.t('features.chatItems.itemsButton', { count })}</span>
        <button
          type="button"
          aria-label={t.t('rightSidebar.files')}
          onClick={() => shelf.selection.set(null)}
        >
          <Codicon name="files" />
        </button>
        <button
          type="button"
          aria-label={t.t('common.close')}
          onClick={() => {
            shelf.selection.set(null)
            workspace.sidebar.set(null)
          }}
        >
          <Codicon name="close" />
        </button>
      </header>
      <div className="chat-items" aria-busy={busy}>
        <nav aria-label={t.t('features.chatItems.tabsLabel')}>
          {tabs.map(key => (
            <button key={key} type="button" aria-pressed={tab === key} onClick={() => setTab(key)}>
              {label(key)}
            </button>
          ))}
        </nav>
        {stored.status === 'failed' && (
          <p role="alert">
            {t.t('artifacts.failedLoad')}{' '}
            <button type="button" onClick={() => void outputs.load(refKey(ref))}>
              {t.t('common.retry')}
            </button>
          </p>
        )}
        {jobs.status === 'failed' && (
          <p role="alert">
            {t.t('cron.failedLoad')}{' '}
            <button type="button" onClick={() => void routines.load(profile)}>
              {t.t('common.retry')}
            </button>
          </p>
        )}
        {tab === 'artifacts' && <p>{t.t('features.chatItems.artifactsIntro')}</p>}
        {tabs.map(key => {
          if (key === 'all' || (tab !== 'all' && tab !== key)) return null
          const entries = sections[key]
          if (!entries.length) return null
          const short = tab === 'all' && entries.length > 3
          return (
            <section key={key} data-kind={key}>
              <header>
                <h3>
                  {label(key)} · {entries.length}
                </h3>
                {short && (
                  <button
                    type="button"
                    aria-label={t.t('features.chatItems.seeAll', { section: label(key) })}
                    onClick={() => setTab(key)}
                  >
                    {t.t('features.chatItems.seeAllShort')} <Codicon name="chevron-right" />
                  </button>
                )}
              </header>
              {(short ? entries.slice(0, 3) : entries).map(entry => (
                <button key={entry.key} type="button" title={entry.title} onClick={entry.open}>
                  <div>
                    {entry.image ? <Picture item={entry.image} /> : <Codicon name={entry.icon} size="16px" />}
                  </div>
                  <span>
                    <strong>{entry.title}</strong>
                    <small>{entry.meta}</small>
                  </span>
                  <Codicon name={key === 'web' ? 'link-external' : 'chevron-right'} />
                </button>
              ))}
            </section>
          )
        })}
        {busy ? (
          <p>{t.t('common.loading')}</p>
        ) : (
          (tab === 'all' ? count === 0 : !sections[tab].length) && (
            <div className="chat-items-empty">
              <Codicon name="library" size="24px" />
              <h3>{t.t('features.chatItems.emptyTitle')}</h3>
              <p>{t.t('features.chatItems.emptyDescription')}</p>
            </div>
          )
        )}
      </div>
      {preview && <ItemPreview key={preview.key} item={preview} images={images} select={select} />}
    </>
  )
}

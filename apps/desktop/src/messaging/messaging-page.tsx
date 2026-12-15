/**
 * The Messaging page on main's markup (main `app/messaging/index.tsx` MessagingView in the redesigned page
 * shell): the description, the search in the page's bar, "Applies to", then the platforms beside the open
 * one (main's master-detail: a 14rem list of platforms with their status dots and "Available to install",
 * and the detail with its action bar). The page is keyed to the agent it configures (`?agentProfile=`)
 * and the open platform is `?platform=`. Connections > Messaging draws the same list and detail.
 */

import type { CatalogPlatform } from '@hermes/wire'
import { useState, type ReactNode } from 'react'

import { useChatProfile } from '../app/chat-profile'
import { reviewInstall } from '../app/deep-link-relay'
import type { PageProps } from '../app/pages'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { AppliesTo } from '../settings/scope'
import { Badge } from '../ui/badge'
import { Button } from '../ui/button'
import { cn } from '../ui/cn'
import { PageSearchShell } from '../ui/page/page-search-shell'
import { SearchField } from '../ui/search-field'
import { channelStatus } from './channels'
import {
  PlatformActions,
  PlatformAvatar,
  PlatformDetail,
  StatusDot,
  usePlatformEditor,
} from './platform-detail'
import { useChannels, type Channels } from './use-channels'
import './messaging.css'

type Props = PageProps & { readonly embedded?: boolean }

const catalogId = (name: string): string => `catalog:${name}`

/** The detail column and its docked action bar (main master-detail.tsx DetailColumn). */
const Detail = ({ data, platform }: { readonly data: Channels; readonly platform: string }) => {
  const channel = data.platforms.value?.channels.find(row => row.platform === platform)
  if (!channel) return null
  return <PlatformDetailColumn channel={channel} data={data} key={channel.platform} />
}

const PlatformDetailColumn = ({ data, channel }: Parameters<typeof usePlatformEditor>[0]) => {
  const editor = usePlatformEditor({ data, channel })
  return (
    <main className="msg-editor flex min-h-0 flex-col overflow-hidden" data-platform={channel.platform}>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain [scrollbar-gutter:stable]">
        <div className="mx-auto max-w-2xl space-y-5 px-5 py-4">
          <PlatformDetail data={data} editor={editor} />
        </div>
      </div>
      <footer className="shrink-0 bg-(--ui-chat-surface-background) px-5 py-2.5">
        <div className="mx-auto flex max-w-2xl flex-wrap items-center gap-2">
          <PlatformActions editor={editor} />
        </div>
      </footer>
    </main>
  )
}

/** A catalogue platform: what it is, then its install review in the Hermes Market (main
 *  catalog-platforms.tsx: Install turns it on, then its credentials are entered here). */
const CatalogDetail = ({ row, profile }: { readonly row: CatalogPlatform; readonly profile: string }) => {
  const services = useServices()
  const { t } = services
  return (
    <main className="flex min-h-0 flex-col overflow-hidden">
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain [scrollbar-gutter:stable]">
        <div className="mx-auto max-w-2xl space-y-5 px-5 py-4" data-catalog-platform={row.name}>
          <header className="flex items-start gap-3">
            <PlatformAvatar platform={row.name} />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="min-w-0 truncate text-sm font-semibold tracking-tight">{row.title}</h3>
                <Badge size="xs" variant={row.badge === 'official' ? 'default' : 'success'}>
                  {t.t(`messaging.catalog.badges.${row.badge}`)}
                </Badge>
                <Badge size="xs" variant="muted">
                  {t.t('messaging.catalog.notInstalled')}
                </Badge>
              </div>
              <p className="mt-1 text-[length:var(--conversation-caption-font-size)] leading-(--conversation-caption-line-height) text-(--ui-text-tertiary)">
                {row.summary}
              </p>
            </div>
          </header>
          <p className="text-xs text-muted-foreground">
            {t.t('messaging.catalog.intro', { name: row.title })}
          </p>
        </div>
      </div>
      <footer className="shrink-0 bg-(--ui-chat-surface-background) px-5 py-2.5">
        <div className="mx-auto flex max-w-2xl flex-wrap items-center gap-2">
          <Button
            className="ml-auto"
            onClick={() =>
              reviewInstall(services, profile, { tab: 'plugins', plugin: { catalog: row.name } })
            }
            size="sm"
          >
            {t.t('messaging.catalog.install')}
          </Button>
        </div>
      </footer>
    </main>
  )
}

const Platforms = ({
  data,
  query,
  selected,
  show,
}: {
  readonly data: Channels
  readonly query: string
  readonly selected: string | undefined
  readonly show: (platform: string) => void
}) => {
  const { t } = useServices()
  const directory = data.platforms.value
  if (!directory)
    return data.platforms.status === 'failed' ? (
      <p className="msg-error" role="alert">
        {t.t('messaging.loadFailed')} {String(data.platforms.error)}
      </p>
    ) : (
      <p className="px-5 py-4 text-xs text-muted-foreground" role="status">
        {t.t('messaging.loading')}
      </p>
    )
  const needle = query.trim().toLowerCase()
  const audience = data.pairing.value?.users ?? []
  const shown = directory.channels.filter(
    channel =>
      !needle ||
      [channel.platform, channel.label, channel.description].some(value =>
        value.toLowerCase().includes(needle),
      ),
  )
  const available = directory.available.filter(
    row => !needle || [row.name, row.title, row.summary].some(value => value.toLowerCase().includes(needle)),
  )
  const catalog = selected?.startsWith('catalog:')
    ? directory.available.find(row => catalogId(row.name) === selected)
    : undefined
  const focus = catalog ? undefined : (shown.find(row => row.platform === selected) ?? shown[0])
  return (
    <div className="master-detail flex h-full min-h-0 flex-col">
      <div className="grid min-h-0 flex-1 grid-cols-1 sm:grid-cols-[14rem_minmax(0,1fr)]">
        <aside className="flex min-h-0 flex-col p-2">
          <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain [scrollbar-gutter:stable]">
            <ul className="space-y-1">
              {shown.map(channel => {
                const live = data.gateway.value?.platforms.find(entry => entry.name === channel.platform)
                const waiting = audience.filter(
                  entry => entry.platform === channel.platform && entry.request_id,
                ).length
                const active = focus?.platform === channel.platform
                return (
                  <li key={channel.platform}>
                    <button
                      className={cn(
                        'row-hover flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left hover:text-foreground',
                        active
                          ? 'bg-(--ui-row-active-background) text-foreground'
                          : 'text-(--ui-text-secondary)',
                      )}
                      data-channel={channel.platform}
                      onClick={() => show(channel.platform)}
                      type="button"
                    >
                      <PlatformAvatar platform={channel.platform} />
                      <span className="flex min-w-0 flex-1 items-center justify-between gap-2">
                        <span className="truncate text-[length:var(--conversation-text-font-size)] font-normal">
                          {channel.label}
                        </span>
                        <span className="flex shrink-0 items-center gap-1.5">
                          {waiting > 0 && (
                            <span
                              aria-label={t.t('messaging.pendingAria', { count: waiting })}
                              className="msg-waiting"
                            >
                              {waiting}
                            </span>
                          )}
                          <StatusDot tone={channelStatus(channel, live, t).tone} />
                        </span>
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
            {available.length > 0 && (
              <div className="mt-4">
                <h4 className="px-2 text-xs font-semibold tracking-[0.14em] text-muted-foreground uppercase">
                  {t.t('messaging.catalog.sectionTitle')}
                </h4>
                <ul className="mt-2 space-y-1">
                  {available.map(row => (
                    <li key={row.name}>
                      <button
                        className={cn(
                          'row-hover flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left hover:text-foreground',
                          catalog?.name === row.name
                            ? 'bg-(--ui-row-active-background) text-foreground'
                            : 'text-(--ui-text-secondary)',
                        )}
                        onClick={() => show(catalogId(row.name))}
                        type="button"
                      >
                        <PlatformAvatar platform={row.name} />
                        <span className="min-w-0 flex-1 truncate text-[length:var(--conversation-text-font-size)]">
                          {row.title}
                        </span>
                        <Badge size="xs" variant={row.badge === 'official' ? 'default' : 'success'}>
                          {t.t(`messaging.catalog.badges.${row.badge}`)}
                        </Badge>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {shown.length === 0 && available.length === 0 && (
              <p className="px-2 py-1.5 text-xs text-muted-foreground">
                {t.t('messaging.emptyQuery', { query })}
              </p>
            )}
          </div>
        </aside>
        {catalog ? (
          <CatalogDetail profile={data.profile} row={catalog} />
        ) : focus ? (
          <Detail data={data} platform={focus.platform} />
        ) : null}
      </div>
    </div>
  )
}

/** The served agent's page: its platforms feed the search's hints (main: the first five names). */
const Served = ({
  profile,
  query,
  embedded,
  go,
}: {
  readonly profile: string
  readonly query: PageProps['query']
  readonly embedded: boolean
  readonly go: (profile: string, platform?: string) => void
}) => {
  const { t } = useServices()
  const data = useChannels(profile)
  const [search, setSearch] = useState('')
  const hints = (data.platforms.value?.channels ?? [])
    .slice(0, 5)
    .map(channel => t.t('common.tryHint', { term: channel.label.toLowerCase() }))
  const field = (
    <SearchField
      aria-label={t.t('messaging.search')}
      containerClassName="w-full min-w-0"
      hints={hints}
      onChange={setSearch}
      placeholder={t.t('messaging.search')}
      value={search}
      variant="box"
    />
  )
  const platforms = (
    <Platforms
      data={data}
      query={search}
      selected={query['platform']}
      show={platform => go(profile, platform)}
    />
  )
  if (embedded)
    return (
      <div className="msg-embedded flex h-full min-h-0 flex-col">
        <div className="page-header-search px-3 py-2">{field}</div>
        {platforms}
      </div>
    )
  return (
    <MessagingShell profile={profile} go={go} search={field}>
      {platforms}
    </MessagingShell>
  )
}

const MessagingShell = ({
  profile,
  go,
  search,
  children,
}: {
  readonly profile: string
  readonly go: (profile: string) => void
  readonly search?: ReactNode
  readonly children: ReactNode
}) => {
  const { t } = useServices()
  return (
    <PageSearchShell
      className="market-page msg-page"
      pageDescription={t.t('features.pageFrame.messagingDescription')}
      pageTitle={t.t('sidebar.nav.messaging')}
      search={search}
    >
      <div className="flex h-full min-h-0 flex-col">
        <AppliesTo
          className="border-b border-(--ui-stroke-secondary) px-3 py-2"
          onChoose={go}
          value={profile}
        />
        <div className="min-h-0 flex-1">{children}</div>
      </div>
    </PageSearchShell>
  )
}

export const MessagingPage = ({ query, embedded = false }: Props) => {
  const { t, profiles, navigate, backends } = useServices()
  const directory = useStore(profiles.state)
  const current = useChatProfile()
  const name = query['agentProfile'] || query['profile'] || current
  const served =
    (!query['connection'] || query['connection'] === backends.connection) &&
    directory.value?.profiles.some(p => p.name === name)
  const go = (profile: string, platform?: string) => {
    const next: Record<string, string> = { ...query, connection: backends.connection, agentProfile: profile }
    if (platform) next['platform'] = platform
    else delete next['platform']
    navigate({ kind: 'page', page: embedded ? 'connections' : 'messaging', query: next })
  }
  if (served) return <Served embedded={embedded} go={go} key={name} profile={name} query={query} />
  const status = (
    <p className="px-5 py-4 text-xs text-muted-foreground" role="status">
      {t.t(directory.status === 'loading' ? 'messaging.loading' : 'profiles.notServedHere')}
    </p>
  )
  return embedded ? (
    status
  ) : (
    <MessagingShell go={go} profile={name}>
      {status}
    </MessagingShell>
  )
}

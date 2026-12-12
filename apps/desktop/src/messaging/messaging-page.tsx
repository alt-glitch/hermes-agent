import {
  IconBrandDiscord,
  IconBrandSlack,
  IconBrandTelegram,
  IconBrandWhatsapp,
  IconMail,
  IconMessageCircle,
  IconMessages,
  IconPhone,
} from '@tabler/icons-react'
import { Dialog } from 'radix-ui'
import { useState } from 'react'
import { useChatProfile } from '../app/chat-profile'
import type { PageProps } from '../app/pages'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { profileLabel } from '../settings/scope'
import { Button } from '../ui/button'
import { Codicon } from '../ui/icon'
import { Restart } from './access'
import { ChannelEditor } from './channel-editor'
import { channelStatus, type Filter } from './channels'
import { useChannels } from './use-channels'
import './messaging.css'

const icons: Readonly<Record<string, typeof IconMail>> = {
  telegram: IconBrandTelegram,
  slack: IconBrandSlack,
  discord: IconBrandDiscord,
  whatsapp: IconBrandWhatsapp,
  whatsapp_cloud: IconBrandWhatsapp,
  email: IconMail,
  sms: IconPhone,
  signal: IconMessageCircle,
}
const filters: readonly Filter[] = ['all', 'good', 'warn', 'bad', 'muted']

type Props = PageProps & { readonly embedded?: boolean }

export const MessagingPage = ({ query, embedded = false }: Props) => {
  const { t, profiles, navigate, backends } = useServices()
  const directory = useStore(profiles.state)
  const current = useChatProfile()
  const name = query['agentProfile'] || query['profile'] || current
  const served =
    (!query['connection'] || query['connection'] === backends.connection) &&
    directory.value?.profiles.some(p => p.name === name)
  const show = (profile: string, platform?: string) => {
    const next = { ...query, connection: backends.connection, agentProfile: profile }
    const copy: Record<string, string> = { ...next }
    if (platform) copy['platform'] = platform
    else delete copy['platform']
    navigate({ kind: 'page', page: embedded ? 'connections' : 'messaging', query: copy })
  }
  const content = served ? (
    <Platforms key={name} profile={name} selected={query['platform']} show={id => show(name, id)} />
  ) : (
    <p role="status">
      {t.t(directory.status === 'loading' ? 'messaging.loading' : 'profiles.notServedHere')}
    </p>
  )
  if (embedded) return <div className="msg-inner">{content}</div>
  return (
    <section data-page-surface="" className="msg-page">
      <div className="msg-inner">
        <header className="msg-line">
          <h1>{t.t('sidebar.nav.messaging')}</h1>
          <label>
            {t.t('settings.profileScope.appliesTo')}
            <select value={name} onChange={e => show(e.currentTarget.value)}>
              {!served && (
                <option disabled value={name}>
                  {name}
                </option>
              )}
              {directory.value?.profiles.map(p => (
                <option value={p.name} key={p.name}>
                  {p.display_name || profileLabel(p.name)}
                </option>
              ))}
            </select>
          </label>
        </header>
        {content}
      </div>
    </section>
  )
}

const Platforms = ({
  profile,
  selected,
  show,
}: {
  readonly profile: string
  readonly selected: string | undefined
  readonly show: (platform?: string) => void
}) => {
  const { t } = useServices()
  const data = useChannels(profile)
  const [search, setSearch] = useState('')
  const [filter, setTone] = useState<Filter>('all')
  const directory = data.platforms.value?.channels
  const audience = data.pairing.value?.users ?? []
  const refresh = (
    <Button
      type="button"
      size="icon"
      variant="ghost"
      aria-label={t.t('common.refresh')}
      onClick={() => void data.refresh()}
    >
      <Codicon name="refresh" />
    </Button>
  )
  if (!directory)
    return data.platforms.status === 'failed' ? (
      <p role="alert">
        {t.t('messaging.loadFailed')} {String(data.platforms.error)} {refresh}
      </p>
    ) : (
      <p role="status">{t.t('messaging.loading')}</p>
    )
  const rows = directory.map(channel => {
    const live = data.gateway.value?.platforms.find(entry => entry.name === channel.platform)
    const waiting = audience.filter(entry => entry.platform === channel.platform && entry.request_id).length
    return { channel, waiting, ...channelStatus(channel, live, t) }
  })
  const totals = filters
    .map(id => ({ id, count: rows.filter(row => id === 'all' || row.tone === id).length }))
    .filter(option => option.count > 0)
  const active = totals.length > 2 && totals.some(option => option.id === filter) ? filter : 'all'
  const needle = search.trim().toLowerCase()
  const shown = rows.filter(
    ({ channel, tone }) =>
      (active === 'all' || active === tone) &&
      (channel.label.toLowerCase().includes(needle) || channel.platform.includes(needle)),
  )
  const classic = t.shell === 'classic'
  const focus = rows.find(row => row.channel.platform === selected) ?? (classic ? shown[0] : undefined)
  const editor = focus && <ChannelEditor key={focus.channel.platform} data={data} channel={focus.channel} />
  return (
    <>
      <div className="msg-line">
        <input
          type="search"
          value={search}
          placeholder={t.t('messaging.search')}
          aria-label={t.t('messaging.search')}
          onChange={event => setSearch(event.currentTarget.value)}
        />
        {totals.length > 2 && (
          <select
            aria-label={t.t('messaging.filter')}
            value={active}
            onChange={event => setTone(filters.find(id => id === event.currentTarget.value) ?? 'all')}
          >
            {totals.map(({ id, count }) => (
              <option key={id} value={id}>
                {t.t(`messaging.statusFilter.${id}`)} ({count})
              </option>
            ))}
          </select>
        )}
        {refresh}
      </div>
      {data.platforms.status === 'failed' && <p role="alert">{String(data.platforms.error)}</p>}
      {directory.some(c => c.restart_required) && !focus?.channel.restart_required && <Restart data={data} />}
      <div className={classic ? 'msg-master' : 'msg-directory'}>
        <div>
          {shown.length === 0 && <p>{t.t('messaging.emptyQuery', { query: search })}</p>}
          {[true, false].map(configured => {
            const group = shown.filter(row => row.channel.configured === configured)
            if (!group.length) return null
            return (
              <section className="msg-group" key={String(configured)}>
                <h3>
                  {t.t(configured ? 'messaging.sections.setUp' : 'messaging.sections.notSetUp')}{' '}
                  <span className="msg-subtitle">{group.length}</span>
                </h3>
                <div className="msg-grid">
                  {group.map(({ channel, waiting, tone, text }) => {
                    const Icon = icons[channel.platform] ?? IconMessages
                    return (
                      <button
                        className="msg-row"
                        type="button"
                        data-channel={channel.platform}
                        key={channel.platform}
                        aria-pressed={focus?.channel === channel}
                        onClick={() => show(channel.platform)}
                      >
                        <span className="msg-logo">
                          <Icon size={21} />
                        </span>
                        <span className="msg-label">
                          {channel.label}
                          {configured && <span data-tone={tone}>{text}</span>}
                        </span>
                        {waiting > 0 && <small>{t.t('messaging.waitingChip', { count: waiting })}</small>}
                        <Codicon name="chevron-right" />
                      </button>
                    )
                  })}
                </div>
              </section>
            )
          })}
        </div>
        {classic
          ? focus && (
              <section className="msg-detail">
                <h2>
                  {focus.channel.label} · {focus.text}
                </h2>
                {editor}
              </section>
            )
          : focus && (
              <Dialog.Root
                open
                onOpenChange={open => {
                  if (!open) show()
                }}
              >
                <Dialog.Portal>
                  <Dialog.Overlay className="msg-overlay" />
                  <Dialog.Content className="msg-sheet" aria-describedby={undefined}>
                    <div className="msg-line">
                      <Dialog.Title>
                        {focus.channel.label} · {focus.text}
                      </Dialog.Title>
                      <Dialog.Close aria-label={t.t('common.close')}>
                        <Codicon name="close" />
                      </Dialog.Close>
                    </div>
                    {editor}
                  </Dialog.Content>
                </Dialog.Portal>
              </Dialog.Root>
            )}
      </div>
    </>
  )
}

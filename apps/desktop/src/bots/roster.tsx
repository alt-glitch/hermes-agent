import type { Profile } from '@hermes/wire'
import { useEffect } from 'react'

import { useServices } from '../app/services'
import { useCommands } from '../commands/commands'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { profileLabel } from '../profiles/label'
import { AgentOrb } from '../ui/agent-orb'
import { Codicon } from '../ui/icon'
import { GroupRows } from './group-rows'
import { rowAge } from '../ui/time'
import './roster.css'

const BotRow = ({ profile }: { readonly profile: Profile }) => {
  const { t, clock, route, backends, sessions } = useServices()
  const { bots, newChat } = useCommands()
  const { name } = profile
  const card = bots.preview(name)
  const opening = useStore(bots.opening, value => value === name)
  const page = useStore(sessions(name).state, state => state.value)
  useEffect(() => {
    void card.load(name)
  }, [card, name, page])
  const read = useStore(card.state)
  const chat = read.value?.session
  const selected = useStore(
    route,
    r => r.kind === 'session' && (r.owner?.profile ?? backends.home()) === name && r.session === chat?.id,
  )
  const label = profileLabel(profile)
  const detail =
    read.status === 'failed' ? t.t('plugins.hermesBots.bot.loadFailed') : chat?.preview || profile.description
  return (
    <div className="bot-row" data-selected={selected}>
      <button
        aria-busy={opening}
        aria-current={selected}
        aria-label={label}
        className="bot-row-open"
        disabled={opening}
        onClick={() => void bots.open(name)}
        type="button"
      >
        <AgentOrb className="bot-row-avatar" profile={name} />
        <span className="bot-row-copy">
          <span className="bot-row-header">
            <span>{label}</span>
            {chat && <small>{rowAge(t, clock(), chat.last_active_at * 1000)}</small>}
          </span>
          <span className="bot-row-detail">
            @{name}
            {detail && ' · ' + detail}
          </span>
        </span>
      </button>
      <button
        aria-label={t.t('plugins.hermesBots.bot.editTitle') + ': ' + label}
        onClick={() => bots.edit(name)}
        type="button"
      >
        <Codicon name="edit" />
      </button>
      <button
        aria-label={t.t('plugins.hermesBots.bot.newChatWith') + ': ' + label}
        onClick={() => newChat(name)}
        type="button"
      >
        <Codicon name="add" />
      </button>
    </div>
  )
}

export const BotRoster = () => {
  const { profiles, navigate, t } = useServices()
  const { bots } = useCommands()
  const list = useStore(profiles.state, state => state.value?.profiles ?? NONE)
  return (
    <div className="bot-roster" role="tabpanel" aria-label={t.t('common.bots')}>
      <div className="bot-roster-toolbar">
        <span>{t.t('plugins.hermesBots.roster.title')}</span>
        <button
          type="button"
          className="group-create"
          aria-label={t.t('plugins.hermesBots.group.newTitle')}
          onClick={() => bots.group()}
        >
          <Codicon name="comment-discussion" />
        </button>
        <button
          className="bot-create"
          aria-label={t.t('plugins.hermesBots.bot.newTitle')}
          onClick={bots.startCreation}
          type="button"
        >
          <Codicon name="add" />
        </button>
        <button
          aria-label={t.t('profiles.title')}
          onClick={() => navigate({ kind: 'page', page: 'profiles', query: {} })}
          type="button"
        >
          <Codicon name="settings-gear" />
        </button>
      </div>
      <GroupRows />
      {list.map(profile => (
        <BotRow key={profile.name} profile={profile} />
      ))}
    </div>
  )
}

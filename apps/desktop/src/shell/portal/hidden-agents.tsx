/** Hide is a presentation preference. Chats remain searchable, live prompts
 * still need attention, and the agent button still opens its permanent chat. */
import type { Profile } from '@hermes/wire'
import { useMemo } from 'react'
import { useServices } from '../../app/services'
import { useCommands } from '../../commands/commands'
import { useStore } from '../../core/react'
import { combine, derive } from '../../core/store'
import { profileLabel } from '../../profiles/label'
import { hideAgent, HIDDEN_OPEN, showSection } from '../../sessions/agent-list'
import { useEveryProfileSessions } from '../../sessions/every-profile'
import { shownStatus } from '../../transcript/view'
import { AgentOrb } from '../../ui/agent-orb'
import { Codicon } from '../../ui/icon'

const priority = ['approval', 'input', 'running', 'unread'] as const
type Attention = (typeof priority)[number]

export const HiddenAgents = ({
  profiles,
  machine,
}: {
  readonly profiles: readonly Profile[]
  readonly machine: string
}) => {
  const services = useServices()
  const { t, conversations } = services
  const { bots } = useCommands()
  const expanded = useStore(services.prefs, prefs => prefs[HIDDEN_OPEN] === 'true')
  const { rows } = useEveryProfileSessions(
    profiles.map(profile => profile.name),
    false,
  )
  const live = useMemo(
    () =>
      combine(
        rows.flatMap(({ profile, session }) => {
          const chat = conversations.peek(profile, session.id)
          return chat
            ? [
                derive(chat.transcript, state => {
                  const reason: Attention | null = state.prompts.some(prompt => prompt.kind === 'approval')
                    ? 'approval'
                    : state.prompts.length
                      ? 'input'
                      : shownStatus(state).running
                        ? 'running'
                        : null
                  return { profile, reason }
                }),
              ]
            : []
        }),
      ),
    [conversations, rows],
  )
  const events = useStore(live)
  const attention = (name: string) =>
    priority.find(reason =>
      reason === 'unread'
        ? rows.some(row => row.profile === name && row.session.unread)
        : events.some(event => event.profile === name && event.reason === reason),
    )
  const agents = profiles
    .map(profile => ({ profile, reason: attention(profile.name) }))
    .toSorted(
      (a, b) =>
        (a.reason ? priority.indexOf(a.reason) : priority.length) -
        (b.reason ? priority.indexOf(b.reason) : priority.length),
    )
  const dot = (reason: Attention | undefined) =>
    reason && (
      <span
        className="portal-hidden-dot"
        role="img"
        data-attention={reason}
        aria-label={t.t(`features.hiddenAgent.${reason}`)}
      />
    )
  const label = t.t('features.hiddenAgent.hiddenAgents')
  return (
    <section className="portal-hidden-agents" aria-label={label}>
      <button
        type="button"
        className="portal-section-toggle"
        aria-expanded={expanded}
        onClick={() => showSection(services, HIDDEN_OPEN, !expanded)}
      >
        <Codicon name="eye-closed" /> {label} {dot(agents[0]?.reason)} {agents.length}
        <Codicon name={expanded ? 'chevron-down' : 'chevron-right'} />
      </button>
      {expanded &&
        agents.map(({ profile, reason }) => (
          <div className="portal-hidden-row" key={profile.name}>
            <button
              type="button"
              className="portal-agent-card-main"
              onClick={() => void bots.open(profile.name)}
            >
              <AgentOrb profile={profile.name} className="portal-agent-avatar-small" />
              <span>{profileLabel(profile)}</span>
              {dot(reason)}
            </button>
            <button
              type="button"
              className="portal-hidden-show"
              aria-label={t.t('features.hiddenAgent.show') + ': ' + profileLabel(profile) + ' · ' + machine}
              onClick={() => hideAgent(services, profile.name, false)}
            >
              {t.t('features.hiddenAgent.show')}
            </button>
          </div>
        ))}
    </section>
  )
}

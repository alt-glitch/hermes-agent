/** Only the selected conversation asks for its meter, between turns. A reconnect,
 * rewind or tab change discards the previous owner's pending answer. */
import { RpcError, type SessionContext, type SessionId } from '@hermes/wire'
import { Popover } from 'radix-ui'
import { useEffect, useMemo } from 'react'
import { useServices } from '../../app/services'
import { useLive } from '../../conversation/chat-view'
import { createResource } from '../../core/latest'
import { useStore } from '../../core/react'
import type { LiveSession } from '../../session/live'
import { shownStatus } from '../../transcript/view'
import { Codicon } from '../../ui/icon'

const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })
const panel = 'shell.statusbar.contextUsagePanel'
const categories = {
  system_prompt: 'system',
  tool_definitions: 'tools',
  subagent_definitions: 'subagents',
  conversation: 'conversation',
  mcp: 'mcp',
  memory: 'memory',
  rules: 'rules',
  skills: 'skills',
}

const known = (name: string): name is keyof typeof categories => Object.hasOwn(categories, name)

export function ContextMeter() {
  const { workspace, backends } = useServices()
  const { key, profile, route } = useStore(workspace.tabs.active)
  if (route.kind !== 'session') return null
  if (route.owner && (route.owner.connection !== backends.connection || route.owner.profile !== profile))
    return null
  return (
    <Selected key={JSON.stringify([key, profile, route.session])} profile={profile} session={route.session} />
  )
}

function Selected({ profile, session }: { profile: string; session: SessionId }) {
  const { backends } = useServices()
  const connected = useStore(backends.attached(profile))
  const live = useLive(profile, session)
  return connected && live ? <Meter live={live} profile={profile} /> : null
}

function Meter({ live, profile }: { live: LiveSession; profile: string }) {
  const { backends, t } = useServices()
  const revision = useStore(live.transcript, state => {
    if (shownStatus(state).running || !state.stored.size) return null
    return JSON.stringify([state.generation, state.tip, state.ended.size, state.removed.size])
  })
  const meter = useMemo(
    () =>
      createResource(async () => {
        const client = await backends.client(profile)
        return client.call('session.context_breakdown', { session: live.id })
      }),
    [backends, live, profile],
  )
  const state = useStore(meter.state)
  useEffect(() => {
    if (revision !== null) void meter.load(revision)
  }, [meter, revision])
  if (state.scope !== revision || revision === null) return null
  if (state.status === 'failed') {
    if (state.error instanceof RpcError && state.error.kind === 'method_not_found') return null
    return (
      <button type="button" className="portal-status-chip" onClick={() => void meter.load(revision)}>
        <Codicon name="refresh" />
        {t.t('shell.statusbar.contextUsage')} · {t.t('common.retry')}
      </button>
    )
  }
  if (!state.value || !state.value.context_used) return null
  return <Usage report={state.value} />
}

function Usage({ report }: { report: SessionContext }) {
  const { t } = useServices()
  const { context_used, context_max, source } = report
  const estimated = source === 'provider_usage' ? '' : '~'
  const used = estimated + compact.format(context_used)
  const max = compact.format(context_max)
  const percent = context_max ? Math.min(100, Math.round((context_used * 100) / context_max)) : null
  const label = context_max ? used + '/' + max : t.t('agents.tokens', { value: used })
  const costs = report.categories.map(({ id, tokens }) => ({
    id,
    tokens,
    name: known(id) ? t.t(`${panel}.categories.${id}`) : id,
    color: known(id) ? `var(--context-usage-${categories[id]})` : 'currentColor',
  }))
  return (
    <Popover.Root>
      <Popover.Trigger className="portal-status-chip" aria-label={t.t('shell.statusbar.contextUsage')}>
        <Codicon name="pie-chart" />
        {label}
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          side="top"
          align="end"
          sideOffset={8}
          collisionPadding={10}
          aria-label={t.t(`${panel}.title`)}
          className="portal-usage"
          data-slot="context-usage-panel"
        >
          <header>
            <strong>{t.t(`${panel}.title`)}</strong>
            <span>{context_max ? t.t(`${panel}.tokenSummary`, { used, max }) : label}</span>
          </header>
          <div className="portal-usage-source">
            <span>
              {source === 'provider_usage'
                ? t.t(`${panel}.measured`)
                : source === 'provider_usage_plus_estimate'
                  ? t.t(`${panel}.mixed`)
                  : t.t(`${panel}.estimated`)}
            </span>
            {percent !== null && (
              <span>
                {estimated}
                {t.t(`${panel}.percentFull`, { percent })}
              </span>
            )}
          </div>
          <div className="portal-usage-source">
            <span>{t.t(`${panel}.costs`)}</span>
            <span>~{compact.format(report.estimated_total)}</span>
          </div>
          <div className="portal-usage-bar" aria-hidden="true">
            {costs.map(row => (
              <span key={row.id} style={{ flexGrow: row.tokens, background: row.color }} />
            ))}
          </div>
          <ul>
            {costs.map(row => (
              <li key={row.id}>
                <i style={{ background: row.color }} />
                <span>{row.name}</span>
                <span>~{compact.format(row.tokens)}</span>
              </li>
            ))}
          </ul>
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  )
}

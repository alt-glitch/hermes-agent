/** Only the selected conversation asks for its meter, between turns. A reconnect,
 * rewind or tab change discards the previous owner's pending answer. */
import { RpcError, type SessionContext, type SessionId } from '@hermes/wire'
import { Popover } from 'radix-ui'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useServices } from '../../app/services'
import { useLive } from '../../conversation/chat-view'
import { createResource } from '../../core/latest'
import { useStore } from '../../core/react'
import { ConfirmDialog } from '../../menus/dialogs'
import type { LiveSession } from '../../session/live'
import { shownStatus } from '../../transcript/view'
import { Codicon } from '../../ui/icon'
import { STATUS_ACTION, StatusChip } from './status-chip'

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
    if (shownStatus(state).running || (!state.header && !state.stored.size)) return null
    return JSON.stringify([
      state.generation,
      state.tip,
      state.runs.at(-1)?.ids.at(-1),
      state.ended.size,
      state.removed.size,
      state.header?.model,
      state.header?.provider,
      state.header?.message_count,
    ])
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
      <StatusChip item="context-usage" label={t.t('shell.statusbar.contextUsage')}>
        <button type="button" className={STATUS_ACTION} onClick={() => void meter.load(revision)}>
          <Codicon name="refresh" />
          <span className="truncate">
            {t.t('shell.statusbar.contextUsage')} · {t.t('common.retry')}
          </span>
        </button>
      </StatusChip>
    )
  }
  if (!state.value) return null
  return (
    <Usage
      key={revision}
      report={state.value}
      live={live}
      profile={profile}
      refresh={() => {
        if (meter.state.get().scope === revision) void meter.load(revision)
      }}
    />
  )
}

function Usage({
  report,
  live,
  profile,
  refresh,
}: {
  report: SessionContext
  live: LiveSession
  profile: string
  refresh: () => void
}) {
  const { backends, t, toasts } = useServices()
  const [confirm, setConfirm] = useState(false)
  const [failure, setFailure] = useState<string>()
  const current = useRef(true)
  useEffect(() => {
    current.current = true
    return () => {
      current.current = false
    }
  }, [])
  const header = useStore(live.transcript, state => state.header)
  const through = useStore(live.transcript, state => state.runs.at(-1)?.ids.at(-1))
  const action = panel + '.compact'
  const summarize = async () => {
    if (!through) return
    setFailure(undefined)
    const client = await backends.client(profile)
    if (!current.current) return
    const result = await client.call('session.compress', { session: live.id, through }).catch(error => {
      if (error instanceof RpcError && ['busy', 'conflict', 'unsupported'].includes(error.kind))
        setFailure(error.message)
      throw error
    })
    if (!current.current) return
    if (result.outcome === 'aborted') throw new Error(t.t('assistant.thread.errorCompressFailed'))
    const changed = result.outcome === 'compacted' || result.outcome === 'fallback'
    toasts.show({
      kind: changed ? 'success' : 'info',
      message: changed
        ? t.t('notifications.compressDeferredDone') +
          ' · ' +
          compact.format(result.tokens_before) +
          ' → ' +
          compact.format(result.tokens_after)
        : t.t(`${action}.unchanged`),
    })
    refresh()
  }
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
    <>
      <Popover.Root>
        <StatusChip item="context-usage" label={t.t('shell.statusbar.contextUsage')}>
          <Popover.Trigger className={STATUS_ACTION}>
            <Codicon name="pie-chart" />
            <span className="truncate">{label}</span>
          </Popover.Trigger>
        </StatusChip>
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
            {through && header?.source !== 'cron' && (
              <Popover.Close
                className="portal-usage-compact"
                onClick={() => setConfirm(true)}
                title={t.t(`${action}.hint`)}
                aria-label={t.t(`${action}.action`)}
              >
                <Codicon name="fold" />
                {t.t(`${action}.action`)}
              </Popover.Close>
            )}
          </Popover.Content>
        </Popover.Portal>
      </Popover.Root>
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title={
          header?.title ? t.t(`${action}.questionNamed`, { title: header.title }) : t.t(`${action}.question`)
        }
        description={t.t(`${action}.hint`)}
        confirmLabel={t.t(`${action}.confirm`)}
        busyLabel={t.t(`${action}.working`)}
        failedLabel={failure ?? t.t('assistant.thread.errorCompressFailed')}
        onConfirm={summarize}
      />
    </>
  )
}

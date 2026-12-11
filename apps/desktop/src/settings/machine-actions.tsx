/**
 * This machine's Hermes as the System page and the Command Center act on it: restarting the
 * messaging gateway (`gateway.restart`, owed by the gateway lead), updating Hermes (`updates.*`
 * over IPC: check, then apply what main downloaded), the log viewer (`logs.read`, owed by the cli
 * lead) and start at login (`gatewayService.*`). A verb this backend lacks is said so where the
 * user asked, or its control shows main's empty, disabled state; nothing pretends to have run.
 */

import type { GatewayServiceStatus, ResultOf } from '@hermes/desktop-ipc'
import { IconArrowBarToDown, IconArrowBarToUp, IconCopy, IconSearch } from '@tabler/icons-react'
import { useEffect, useMemo, useRef, useState } from 'react'

import { useServices, type Services } from '../app/services'
import { Toggle } from './controls'
import { LOG_FILES, LOG_LEVELS, callOwed, useOwed, type LogFile, type LogLevel } from './owed-verbs'
import { SettingRow } from './row'
import { settingsRoute } from './tabs'

/** Restart the messaging gateway and say how it went. */
export const restartGateway = async (services: Services): Promise<void> => {
  const { t, toasts } = services
  const done = await callOwed(services.backends, { verb: 'gateway.restart', profile: null, params: {} })
  switch (done.kind) {
    case 'answered':
      toasts.show({
        kind: 'success',
        message: t.t(done.value.running ? 'commandCenter.gatewayRunning' : 'commandCenter.gatewayStopped'),
      })
      return
    case 'loading':
      return
    case 'waiting':
      toasts.show({
        kind: 'warning',
        title: t.t('commandCenter.gatewayRestartFailed'),
        message: t.t('plugins.hermesBots.screen.portalUnsupported'),
      })
      return
    case 'failed':
      toasts.show({ kind: 'error', title: t.t('commandCenter.gatewayRestartFailed'), message: done.message })
      return
    default: {
      const unknown: never = done
      return unknown
    }
  }
}

export type UpdateStatus = ResultOf<'updates.status'>

/** Main's update state, kept current; null until main answers (or when it has none). */
export const useUpdates = (): [UpdateStatus | null, () => void] => {
  const { bridge } = useServices()
  const [status, setStatus] = useState<UpdateStatus | null>(null)
  useEffect(() => {
    let live = true
    bridge.invoke('updates.status').then(
      next => live && setStatus(next),
      () => undefined,
    )
    const off = bridge.on('updates.changed', setStatus)
    return () => {
      live = false
      off()
    }
  }, [bridge])
  const check = () => void bridge.invoke('updates.check', { force: true }).then(setStatus, () => undefined)
  return [status, check]
}

/**
 * "Update Hermes": install what main has ready or found; otherwise look for one, and open the
 * updates section so the user sees the answer (main's update panel).
 */
export const updateHermes = (services: Services, status: UpdateStatus | null): void => {
  const { bridge, navigate, t, toasts } = services
  if (status !== null && (status.state === 'available' || status.state === 'ready')) {
    bridge.invoke('updates.apply').catch((error: unknown) =>
      toasts.show({
        kind: 'error',
        title: t.t('updates.checkFailedTitle'),
        message: error instanceof Error ? error.message : String(error),
      }),
    )
    return
  }
  if (status !== null && status.state === 'unsupported') {
    toasts.show({ kind: 'warning', title: t.t('updates.notAvailableTitle'), message: t.t('updates.unsupportedMessage') })
    return
  }
  bridge.invoke('updates.check', { force: true }).catch(() => undefined)
  navigate(settingsRoute('about'))
}

const Tabs = <T extends string>({
  values,
  value,
  onChange,
  label,
}: {
  readonly values: readonly T[]
  readonly value: T
  readonly onChange: (next: T) => void
  readonly label: string
}) => (
  <div aria-label={label} className="cc-tabs" role="group">
    {values.map(item => (
      <button
        aria-pressed={item === value}
        className="cc-tab"
        data-active={item === value}
        key={item}
        onClick={() => onChange(item)}
        type="button"
      >
        {item}
      </button>
    ))}
  </div>
)

const LINES = 200

/** The recent lines of one log file at one level, narrowed by a search, newest at the bottom. */
export const LogViewer = () => {
  const { t, toasts } = useServices()
  const [file, setFile] = useState<LogFile>('agent')
  const [level, setLevel] = useState<LogLevel>('all')
  const [query, setQuery] = useState('')
  const { state } = useOwed('logs.read', null, { file, level, lines: LINES }, `${file}/${level}`)
  const box = useRef<HTMLDivElement>(null)
  const lines = useMemo(() => {
    if (state.kind !== 'answered') return []
    const needle = query.trim().toLowerCase()
    return needle === '' ? state.value.lines : state.value.lines.filter(line => line.toLowerCase().includes(needle))
  }, [query, state])
  useEffect(() => {
    const element = box.current
    if (element !== null) element.scrollTop = element.scrollHeight
  }, [lines])
  const shown = lines.length > 0
  const empty =
    state.kind === 'failed'
      ? state.message
      : state.kind === 'answered' && state.value.lines.length > 0
        ? t.t('settings.search.noResults', { query })
        : t.t('commandCenter.noLogs')
  return (
    <div className="cc-logs">
      <div className="cc-logs-head">
        <span className="cc-label">{t.t('commandCenter.recentLogs')}</span>
        <div className="cc-logs-tools">
          <Tabs label={t.t('commandCenter.logFile')} onChange={setFile} value={file} values={LOG_FILES} />
          <Tabs label={t.t('commandCenter.logLevel')} onChange={setLevel} value={level} values={LOG_LEVELS} />
          <label className="cc-search">
            <IconSearch size={14} />
            <input
              aria-label={t.t('commandCenter.logSearchPlaceholder')}
              onChange={event => setQuery(event.target.value)}
              placeholder={t.t('commandCenter.logSearchPlaceholder')}
              type="text"
              value={query}
            />
          </label>
        </div>
      </div>
      <div className="cc-log">
        <div className="cc-log-tools">
          <button
            aria-label="Top of log"
            className="cc-icon"
            disabled={!shown}
            onClick={() => box.current?.scrollTo({ top: 0 })}
            type="button"
          >
            <IconArrowBarToUp size={14} />
          </button>
          <button
            aria-label="Bottom of log"
            className="cc-icon"
            disabled={!shown}
            onClick={() => box.current?.scrollTo({ top: box.current.scrollHeight })}
            type="button"
          >
            <IconArrowBarToDown size={14} />
          </button>
          <button
            aria-label={t.t('common.copy')}
            className="cc-icon"
            disabled={!shown}
            onClick={() =>
              void navigator.clipboard
                .writeText(lines.join('\n'))
                .then(() => toasts.show({ kind: 'success', message: t.t('common.copied') }))
                .catch(() => undefined)
            }
            type="button"
          >
            <IconCopy size={14} />
          </button>
        </div>
        {shown ? (
          <div className="cc-log-lines" ref={box}>
            {lines.map((line, index) => (
              <div className="cc-log-line" key={index}>
                {line}
              </div>
            ))}
          </div>
        ) : (
          <p className="cc-log-empty">{empty}</p>
        )}
      </div>
    </div>
  )
}

type Autostart =
  | { readonly kind: 'hidden' }
  | { readonly kind: 'shown'; readonly status: GatewayServiceStatus; readonly error: string | null }

/** Why the switch is read-only, or null when the user can change it (main's wording). */
const lockedBecause = (services: Services, status: GatewayServiceStatus): string | null => {
  const { t } = services
  if (status.managed || status.reason === 'managed') return t.t('gatewayAutostart.unavailable.managed')
  if (status.reason === 'alias_unavailable') return t.t('gatewayAutostart.unavailable.aliasUnavailable')
  if (status.available) return null
  return status.reason === 'container'
    ? t.t('gatewayAutostart.unavailable.container')
    : t.t('gatewayAutostart.unavailable.unsupported')
}

/**
 * "Run Hermes in the background at login". Hidden until the CLI answers `gateway service-status`
 * (`reason: 'unsupported'` is a CLI or a target that cannot say) and for a window on another machine.
 */
export const GatewayAutostartRow = () => {
  const services = useServices()
  const { t, bridge, toasts } = services
  const [state, setState] = useState<Autostart>({ kind: 'hidden' })
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    let live = true
    const take = (status: GatewayServiceStatus, error: string | null): void => {
      if (!live) return
      setState(!status.available && status.reason === 'unsupported' ? { kind: 'hidden' } : { kind: 'shown', status, error })
    }
    bridge.invoke('gatewayService.status').then(
      result => {
        if (result.ok) take(result.status, null)
        else if (result.status !== null) take(result.status, result.message)
      },
      () => undefined,
    )
    const off = bridge.on('gatewayService.changed', status => take(status, null))
    return () => {
      live = false
      off()
    }
  }, [bridge])
  if (state.kind === 'hidden') return null
  const { status } = state
  const locked = lockedBecause(services, status)
  const label = t.t('gatewayAutostart.title')
  const save = (enabled: boolean) => {
    setSaving(true)
    bridge
      .invoke('gatewayService.set', { enabled })
      .then(
        result => {
          if (!result.ok)
            toasts.show({ kind: 'error', title: t.t('gatewayAutostart.saveFailed'), message: result.message })
          if (result.status !== null) setState({ kind: 'shown', status: result.status, error: null })
        },
        (error: unknown) =>
          toasts.show({
            kind: 'error',
            title: t.t('gatewayAutostart.saveFailed'),
            message: error instanceof Error ? error.message : String(error),
          }),
      )
      .finally(() => setSaving(false))
  }
  const active =
    status.backend === 'launchd'
      ? t.t('gatewayAutostart.status.activeLaunchd')
      : status.backend === 'systemd'
        ? t.t('gatewayAutostart.status.activeSystemd')
        : status.backend === 'windows'
          ? t.t('gatewayAutostart.status.activeWindows')
          : t.t('gatewayAutostart.status.activeGeneric')
  return (
    <SettingRow
      control={<Toggle checked={status.enabled} disabled={locked !== null || saving} label={label} onChange={save} />}
      description={locked ?? t.t('gatewayAutostart.tooltip')}
      kind="switch"
      label={label}
      status={
        state.error ?? (saving ? t.t('gatewayAutostart.status.updating') : status.enabled ? active : undefined)
      }
    />
  )
}

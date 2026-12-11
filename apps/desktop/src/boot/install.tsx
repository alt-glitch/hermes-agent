/** First run without Hermes: the choice, then the installer stage by stage with its own output. */

import type { Bridge, InstallStage, InstallStageState } from '@hermes/desktop-ipc'
import { ChevronDown, ChevronRight, Globe, Loader2, Monitor } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import type { Translator } from '../i18n/load'
import { Codicon } from '../ui/icon'
import { Button } from './button'
import type { InstallView, StageTime } from './machine'
import { Surface, useCopied } from './screens'
import brandDark from './images/nous-girl-dark.png'
import brandLight from './images/nous-girl.png'

const BrandMark = ({ dark }: { readonly dark: boolean }) => (
  <span className="boot-brand">
    <img alt="" src={dark ? brandDark : brandLight} />
  </span>
)

/** `system-packages` reads "System packages"; short names (`uv`) stay as they are. */
export const stageLabel = (name: string): string =>
  name.length <= 3 ? name : name.charAt(0).toUpperCase() + name.slice(1).replaceAll('-', ' ')

export const formatElapsed = (ms: number): string => {
  const s = Math.max(0, Math.floor(ms / 1000))
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

export const formatDuration = (ms: number): string => {
  if (ms < 1000) return `${ms} ms`
  const s = ms / 1000
  if (s < 60) return `${s.toFixed(1)}s`
  const m = Math.floor(s / 60)
  return `${m}m ${Math.round(s - m * 60)}s`
}

export const InstallChoice = ({
  t,
  dark,
  onInstall,
  onConnectExisting,
}: {
  readonly t: Translator
  readonly dark: boolean
  readonly onInstall: () => void
  readonly onConnectExisting: () => void
}) => (
  <Surface className="boot-dimmed">
    <div className="boot-card boot-choice">
      <div className="boot-head">
        <BrandMark dark={dark} />
        <div>
          <h2 className="boot-title-lg">{t.t('install.setupChoiceTitle')}</h2>
          <p className="boot-description">{t.t('install.setupChoiceDesc')}</p>
        </div>
      </div>
      <div className="boot-choice-grid">
        <button className="boot-choice-card" onClick={onConnectExisting} type="button">
          <span className="boot-choice-title">
            <Globe />
            {t.t('install.connectExistingTitle')}
          </span>
          <span className="boot-choice-text">{t.t('install.connectExistingDesc')}</span>
        </button>
        <button className="boot-choice-card" onClick={onInstall} type="button">
          <span className="boot-choice-title">
            <Monitor />
            {t.t('install.installLocalTitle')}
          </span>
          <span className="boot-choice-text">{t.t('install.installLocalDesc')}</span>
        </button>
      </div>
    </div>
  </Surface>
)

const StageIcon = ({ state }: { readonly state: InstallStageState }) => {
  switch (state) {
    case 'running':
      return <Loader2 className="boot-spin" />
    case 'succeeded':
    case 'skipped':
      return <Codicon className="boot-stage-done" name="check" />
    case 'failed':
      return <Codicon className="boot-error-icon" name="error" />
    case 'pending':
      return <span className="boot-stage-pending" />
  }
}

const StageRow = ({
  stage,
  time,
  now,
  t,
}: {
  readonly stage: InstallStage
  readonly time: StageTime | undefined
  readonly now: number
  readonly t: Translator
}) => {
  const state = t.t(`install.stageStates.${stage.state}`)
  let tail = ''
  if (stage.state === 'running')
    tail = time === undefined ? state : `${state} · ${formatElapsed(now - time.started)}`
  else if (stage.state === 'failed') tail = state
  else if (time !== undefined && time.ended !== null) tail = formatDuration(time.ended - time.started)
  return (
    <li className="boot-stage" data-state={stage.state}>
      <div className="boot-stage-main">
        <span className="boot-stage-name">
          {stageLabel(stage.name)}
          <StageIcon state={stage.state} />
        </span>
        {stage.reason !== null && stage.state !== 'pending' && (
          <p className="boot-stage-reason">{stage.reason}</p>
        )}
      </div>
      <span className="boot-stage-tail">{tail}</span>
    </li>
  )
}

/** Ticks once a second while `on`, for the running stage's elapsed time. */
const useNow = (on: boolean, clock: () => number): number => {
  const [now, setNow] = useState(clock)
  useEffect(() => {
    if (!on) return undefined
    const id = window.setInterval(() => setNow(clock()), 1000)
    return () => window.clearInterval(id)
  }, [on, clock])
  return now
}

export const InstallProgress = ({
  install,
  t,
  bridge,
  dark,
  clock,
  onCancel,
  onRetry,
  onClose,
}: {
  readonly install: InstallView
  readonly t: Translator
  readonly bridge: Bridge
  readonly dark: boolean
  readonly clock: () => number
  readonly onCancel: () => void
  readonly onRetry: () => void
  readonly onClose: () => void
}) => {
  const { status, lines } = install
  const running = status.state === 'running'
  const failed = status.state === 'failed' || status.state === 'cancelled'
  const [logOpen, setLogOpen] = useState(false)
  const [copied, copy] = useCopied(bridge)
  const now = useNow(running, clock)
  const end = useRef<HTMLDivElement | null>(null)
  // A failure opens the output: the reason is usually in it.
  useEffect(() => {
    if (failed) setLogOpen(true)
  }, [failed])
  useEffect(() => {
    if (logOpen) end.current?.scrollIntoView({ block: 'end' })
  }, [logOpen, lines.length])
  useEffect(() => {
    if (!failed) return undefined
    const onKey = (event: KeyboardEvent): void => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [failed, onClose])

  const stages = status.state === 'idle' ? [] : status.stages
  const current = stages.find(stage => stage.state === 'running')
  const completed = stages.filter(stage => stage.state === 'succeeded' || stage.state === 'skipped').length
  const units = completed + (!failed && current !== undefined ? 0.5 : 0)
  const percent = stages.length === 0 ? 0 : Math.round((units / stages.length) * 100)
  const started = current === undefined ? undefined : install.times[current.name]?.started
  const progress = t.t('install.progress', { completed, total: stages.length })
  const reason = status.state === 'failed' ? status.reason : null
  const transcript = (): string => {
    const text = lines
      .map(line => (line.stage === null ? line.line : `[${line.stage}] ${line.line}`))
      .join('\n')
    return reason === null ? text : `Error: ${reason}\n\n${text}`
  }

  return (
    <Surface className="boot-dimmed">
      <div className="boot-card boot-install">
        <div className="boot-head boot-install-head">
          {!failed && <BrandMark dark={dark} />}
          <div>
            <h2 className="boot-title-lg">
              {t.t(
                failed
                  ? 'install.failedTitle'
                  : running
                    ? 'install.settingUpTitle'
                    : 'install.finishingTitle',
              )}
            </h2>
            <p className="boot-description">{t.t(failed ? 'install.failedDesc' : 'install.activeDesc')}</p>
          </div>
        </div>
        <div className="boot-install-body">
          {stages.length > 0 && (
            <div className="boot-progress">
              <div className="boot-progress-label">
                <span>
                  {progress}
                  {current !== undefined && t.t('install.currentStage', { stage: stageLabel(current.name) })}
                  {started !== undefined && ` (${formatElapsed(now - started)})`}
                </span>
                <span>{percent}%</span>
              </div>
              <div
                aria-label={progress}
                aria-valuemax={100}
                aria-valuemin={0}
                aria-valuenow={percent}
                className="boot-bar"
                data-failed={failed || undefined}
                role="progressbar"
              >
                <span style={{ width: `${percent}%` }} />
              </div>
            </div>
          )}
          {stages.length === 0 && running && (
            <div className="boot-fetching">
              <Loader2 className="boot-spin" />
              <span>{t.t('install.fetchingManifest')}</span>
            </div>
          )}
          {reason !== null && (
            <div className="boot-install-error">
              <Codicon className="boot-error-icon" name="error" />
              <div>
                <div className="boot-install-error-title">{t.t('install.error')}</div>
                <p>{reason}</p>
              </div>
            </div>
          )}
          {stages.length > 0 && (
            <ol className="boot-stages">
              {stages.map(stage => (
                <StageRow key={stage.name} now={now} stage={stage} t={t} time={install.times[stage.name]} />
              ))}
            </ol>
          )}
          <div className="boot-log-toggle">
            <Button onClick={() => setLogOpen(open => !open)} size="xs" variant="ghost">
              {logOpen ? <ChevronDown /> : <ChevronRight />}
              <span>{t.t(logOpen ? 'install.hideOutput' : 'install.showOutput')}</span>
              <span>({t.t('install.lines', { count: lines.length })})</span>
            </Button>
            {logOpen && (
              <div className="boot-log" data-failed={failed || undefined}>
                {lines.length === 0 ? (
                  <div>{t.t('install.noOutput')}</div>
                ) : (
                  lines.map((line, index) => (
                    // oxlint-disable-next-line react/no-array-index-key -- lines are append-only; the index is their identity
                    <div data-stream={line.stream} key={index}>
                      {line.stage !== null && <span className="boot-log-stage">[{line.stage}] </span>}
                      {line.line}
                    </div>
                  ))
                )}
                <div ref={end} />
              </div>
            )}
          </div>
        </div>
        {running && (
          <div className="boot-footer boot-footer-end">
            <Button disabled={install.cancelling} onClick={onCancel} size="sm" variant="ghost">
              {install.cancelling && <Loader2 className="boot-spin" />}
              {t.t(install.cancelling ? 'install.cancelling' : 'install.cancelInstall')}
            </Button>
          </div>
        )}
        {failed && (
          <div className="boot-footer">
            <span className="boot-hint" />
            <div className="boot-actions">
              <Button onClick={onClose} size="sm" variant="ghost">
                {t.t('common.close')}
              </Button>
              <Button onClick={() => bridge.send('log.reveal')} size="sm" variant="ghost">
                {t.t('install.openLogs')}
              </Button>
              <Button onClick={() => copy(transcript())} size="sm" variant="secondary">
                {t.t(copied ? 'install.copiedOutput' : 'install.copyOutput')}
              </Button>
              <Button onClick={onRetry} size="sm">
                {t.t('install.reloadRetry')}
              </Button>
            </div>
          </div>
        )}
      </div>
    </Surface>
  )
}

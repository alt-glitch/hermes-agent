/** What the window shows while its backend is starting or after it would not start. */

import type { BackendFailure, BackendStep, Bridge } from '@hermes/desktop-ipc'
import { ExternalLink, FileText, Loader2, RefreshCw, Wrench } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'

import type { Translator } from '../i18n/load'
import { Codicon } from '../ui/icon'
import { Button } from './button'
import { GatewayRecovery } from './gateway-recovery'
import { causeOf, explain, isRemote } from './cause'
import wing from './images/wing-engraved.png'
import './boot.css'

const PORTAL_URL = 'https://portal.nousresearch.com'
const DISCORD_URL = 'https://discord.gg/NousResearch'

/** The whole window, opaque: nothing of an app without a backend shows through. */
export const Surface = ({
  children,
  className,
}: {
  readonly children: ReactNode
  readonly className?: string
}) => (
  <div
    className={className === undefined ? 'boot-surface' : `boot-surface ${className}`}
    data-glass-opaque=""
  >
    {children}
  </div>
)

/** `upgrade`: the backend brings this profile's stored history up to this version first (once, minutes for a
 * large history): the window says why it waits, so a long first start never reads as a stuck one. */
export const ConnectingScreen = ({
  t,
  step,
}: {
  readonly t: Translator
  readonly step: BackendStep | null
}) => (
  <Surface>
    <div className="boot-connecting">
      <img alt="" className="boot-connecting-wing" src={wing} />
      <div className="boot-connecting-copy" role="status">
        <h1 className="boot-connecting-headline">{t.t('boot.loadingDesktopHeadline')}</h1>
        <p className="boot-connecting-subtitle">
          {t.t(step === 'upgrade' ? 'boot.upgradingSubtitle' : 'boot.loadingSubtitle')}
        </p>
      </div>
    </div>
  </Surface>
)

interface Action {
  readonly key: string
  readonly label: string
  readonly icon: ReactNode
  readonly variant: 'default' | 'secondary' | 'ghost'
  readonly run: () => void
}

const actionsFor = (
  failure: BackendFailure,
  t: Translator,
  bridge: Bridge,
  on: { readonly retry: () => void; readonly repair: () => void },
): { readonly actions: readonly Action[]; readonly hint: string } => {
  const open = (url: string) => () => void bridge.invoke('shell.openExternal', { url })
  const retry: Action = {
    key: 'retry',
    label: t.t('boot.failure.retry'),
    icon: <RefreshCw />,
    variant: 'default',
    run: on.retry,
  }
  if (failure.kind === 'cloud-down') {
    return {
      actions: [
        {
          key: 'portal',
          label: t.t('boot.failure.cloudDownCheckPortal'),
          icon: <ExternalLink />,
          variant: 'default',
          run: open(PORTAL_URL),
        },
        { ...retry, variant: 'secondary' },
        {
          key: 'discord',
          label: t.t('boot.failure.cloudDownDiscord'),
          icon: null,
          variant: 'ghost',
          run: open(DISCORD_URL),
        },
      ],
      hint: t.t('boot.failure.cloudDownHint'),
    }
  }
  if (isRemote(failure)) return { actions: [retry], hint: t.t('boot.failure.remoteFailureHint') }
  if (causeOf(failure) === 'diskFull') return { actions: [retry], hint: t.t('notifications.errors.diskFull') }
  // A packaged app's runtime is part of the app: only reinstalling the app repairs it.
  if (bridge.boot.packaged) return { actions: [retry], hint: '' }
  return {
    actions: [
      retry,
      {
        key: 'repair',
        label: t.t('boot.failure.repairInstall'),
        icon: <Wrench />,
        variant: 'secondary',
        run: on.repair,
      },
    ],
    hint: t.t('boot.failure.repairHint'),
  }
}

const titleOf = (
  failure: BackendFailure,
  t: Translator,
): { readonly title: string; readonly body: string } => {
  if (failure.kind === 'reauth' || failure.kind === 'unauthorized') {
    return { title: t.t('boot.failure.remoteTitle'), body: t.t('boot.failure.remoteDescription') }
  }
  if (failure.kind === 'cloud-down') {
    return { title: t.t('boot.failure.cloudDownTitle'), body: t.t('boot.failure.cloudDownDescription') }
  }
  return { title: t.t('boot.failure.title'), body: t.t('boot.failure.description') }
}

/**
 * desktop.log's newest lines, read again for each failure (main's boot failure overlay: "Show recent
 * logs", the last 40). A log that cannot be read leaves the toggle out.
 */
const useRecentLogs = (bridge: Bridge, failure: BackendFailure): readonly string[] => {
  const [lines, setLines] = useState<readonly string[]>([])
  useEffect(() => {
    let live = true
    bridge.invoke('log.recent').then(
      recent => live && setLines(recent.lines),
      () => live && setLines([]),
    )
    return () => {
      live = false
    }
  }, [bridge, failure])
  return lines
}

export const FailureScreen = ({
  failure,
  retrying,
  t,
  bridge,
  onRetry,
  onRepair,
}: {
  readonly failure: BackendFailure
  readonly retrying: boolean
  readonly t: Translator
  readonly bridge: Bridge
  readonly onRetry: () => void
  readonly onRepair: () => void
}) => {
  const { title, body } = titleOf(failure, t)
  const { headline, detail } = explain(failure, key => t.t(key))
  const { actions, hint } = actionsFor(failure, t, bridge, { retry: onRetry, repair: onRepair })
  const logs = useRecentLogs(bridge, failure)
  const [showLogs, setShowLogs] = useState(false)
  return (
    <Surface className="boot-dimmed">
      <div aria-labelledby="boot-failure-title" aria-modal className="boot-card boot-failure" role="dialog">
        <div className="boot-failure-head">
          <Codicon className="boot-error-icon" name="error" />
          <div>
            <h2 className="boot-title" id="boot-failure-title">
              {title}
            </h2>
            <p className="boot-description">{body}</p>
          </div>
        </div>
        <div className="boot-failure-body">
          <div className="boot-cause">
            {headline}
            {detail !== null && (
              <details className="boot-details">
                <summary>{t.t('boot.failure.details')}</summary>
                <pre>{detail}</pre>
              </details>
            )}
          </div>
          <div className="boot-actions">
            {actions.map(action => (
              <Button disabled={retrying} key={action.key} onClick={action.run} variant={action.variant}>
                {retrying && action.key === 'retry' ? <Loader2 className="boot-spin" /> : action.icon}
                {action.label}
              </Button>
            ))}
            <Button onClick={() => bridge.send('log.reveal')} variant="ghost">
              <FileText />
              {t.t('boot.failure.openLogs')}
            </Button>
          </div>
          {hint !== '' && <p className="boot-hint">{hint}</p>}
          {!retrying && <GatewayRecovery t={t} bridge={bridge} />}
          {logs.length > 0 && (
            <div className="boot-logs">
              <button className="boot-logs-toggle" onClick={() => setShowLogs(shown => !shown)} type="button">
                {t.t(showLogs ? 'boot.failure.hideRecentLogs' : 'boot.failure.showRecentLogs')}
              </button>
              {showLogs && <pre className="boot-logs-view">{logs.slice(-40).join('\n')}</pre>}
            </div>
          )}
        </div>
      </div>
    </Surface>
  )
}

/** Copies text through main and says so for a moment. */
export const useCopied = (bridge: Bridge): readonly [boolean, (text: string) => void] => {
  const [copied, setCopied] = useState(false)
  const copy = (text: string): void => {
    bridge.send('clipboard.writeText', { text })
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1500)
  }
  return [copied, copy]
}

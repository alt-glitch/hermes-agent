/**
 * Where the agent runs commands (main's `settings/terminal-backend-panel.tsx`, #67203), in the terminal toolset's
 * dialog. Each row carries the backend's readiness probe so a person sees Ready / Needs setup with the reason
 * instead of a bare list. Choosing one that still needs setup is allowed, as the CLI allows it, but asks first:
 * every later chat inherits a backend with no terminal or file tools (d271bed154). An unavailable backend cannot run
 * on this machine at all, so it is dimmed and not offered; the one in use stays visible (447ca80288).
 */
import type { TerminalBackend, TerminalBackends } from '@hermes/wire'
import { useCallback, useEffect, useState } from 'react'

import { useServices } from '../app/services'
import { reportFailure } from '../notify/toasts'
import { Button } from '../ui/button'
import { Codicon } from '../ui/icon'

const blocked = (backend: TerminalBackend) => backend.status === 'unavailable' && !backend.active

export const TerminalBackendPanel = ({ profile }: { readonly profile: string }) => {
  const { t, backends, toasts } = useServices()
  const [data, setData] = useState<TerminalBackends | null>(null)
  const [loading, setLoading] = useState(true)
  const [selecting, setSelecting] = useState<string | null>(null)
  const [asking, setAsking] = useState<TerminalBackend | null>(null)

  const refresh = useCallback(async () => {
    setLoading(true)
    try {
      setData(await (await backends.client(profile)).call('tools.terminal.backends'))
    } catch (error) {
      reportFailure(toasts, t.t('settings.toolsets.terminalBackend.failedLoad'))(error)
    } finally {
      setLoading(false)
    }
  }, [backends, profile, t, toasts])

  useEffect(() => {
    void refresh()
  }, [refresh])

  const choose = async (backend: TerminalBackend) => {
    setAsking(null)
    setSelecting(backend.name)
    try {
      await (await backends.client(profile)).call('tools.terminal.select', { backend: backend.name })
      // A choice changes no probe: follow it here instead of probing every backend again.
      setData(
        current =>
          current && {
            active: backend.name,
            backends: current.backends.map(row => ({ ...row, active: row.name === backend.name })),
          },
      )
      toasts.show({
        kind: 'success',
        title: t.t('settings.toolsets.terminalBackend.selectedTitle'),
        message: t.t('settings.toolsets.terminalBackend.selectedMessage', { backend: backend.label }),
      })
    } catch (error) {
      reportFailure(
        toasts,
        t.t('settings.toolsets.terminalBackend.failedSelect', { backend: backend.label }),
      )(error)
    } finally {
      setSelecting(null)
    }
  }

  const pick = (backend: TerminalBackend) => {
    if (backend.active || selecting !== null || blocked(backend)) return
    if (backend.status === 'needs_setup') setAsking(backend)
    else void choose(backend)
  }

  if (loading && !data)
    return (
      <p className="text-xs text-muted-foreground" role="status">
        {t.t('settings.toolsets.terminalBackend.loading')}
      </p>
    )
  if (!data) return null
  return (
    <section className="grid gap-1.5" aria-label={t.t('settings.toolsets.terminalBackend.sectionTitle')}>
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-[0.72rem] font-medium">
          {t.t('settings.toolsets.terminalBackend.sectionTitle')}
        </span>
        <Button
          aria-label={t.t('connectors.refresh')}
          disabled={loading}
          onClick={() => void refresh()}
          size="sm"
          variant="ghost"
        >
          <Codicon name="refresh" />
        </Button>
      </div>
      {asking && (
        <div
          className="grid gap-1 rounded-lg border border-(--ui-stroke-secondary) p-2 text-xs"
          role="alertdialog"
        >
          <strong>
            {t.t('settings.toolsets.terminalBackend.needsSetupConfirmTitle', { backend: asking.label })}
          </strong>
          <span>
            {asking.detail
              ? t.t('settings.toolsets.terminalBackend.needsSetupConfirmDescription', {
                  detail: asking.detail,
                })
              : t.t('settings.toolsets.terminalBackend.needsSetupConfirmDescriptionGeneric')}
          </span>
          <div className="flex gap-2">
            <Button onClick={() => setAsking(null)} size="sm" variant="outline">
              {t.t('common.cancel')}
            </Button>
            <Button onClick={() => void choose(asking)} size="sm">
              {t.t('settings.toolsets.terminalBackend.needsSetupConfirmAction')}
            </Button>
          </div>
        </div>
      )}
      <div className="grid gap-1">
        {data.backends.map(backend => (
          <button
            aria-pressed={backend.active}
            className="terminal-backend"
            data-backend={backend.name}
            data-status={backend.status}
            disabled={selecting !== null || blocked(backend)}
            key={backend.name}
            onClick={() => pick(backend)}
            type="button"
          >
            <span className="flex flex-wrap items-center gap-2">
              <span className="text-xs font-medium">{backend.label}</span>
              <span
                className="terminal-backend-pill"
                data-tone={backend.status === 'ready' ? 'primary' : 'muted'}
              >
                {t.t(
                  backend.status === 'ready'
                    ? 'settings.toolsets.terminalBackend.ready'
                    : backend.status === 'needs_setup'
                      ? 'settings.toolsets.terminalBackend.needsSetup'
                      : 'settings.toolsets.terminalBackend.unavailable',
                )}
              </span>
              {backend.active && (
                <span className="terminal-backend-pill" data-tone="primary">
                  {t.t('settings.toolsets.terminalBackend.inUse')}
                </span>
              )}
            </span>
            {backend.description && (
              <span className="text-[0.68rem] text-muted-foreground">{backend.description}</span>
            )}
            {backend.status !== 'ready' && backend.detail && (
              <span className="text-[0.68rem] text-ds-warning">
                {backend.detail}
                {backend.active && ` ${t.t('settings.toolsets.terminalBackend.needsSetupHint')}`}
              </span>
            )}
          </button>
        ))}
      </div>
    </section>
  )
}

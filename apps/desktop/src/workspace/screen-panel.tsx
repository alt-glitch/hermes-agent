import { useEffect, useState, type KeyboardEvent, type PointerEvent } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { useGateways } from '../gateways/use-gateways'
import { ResizePane } from '../panes/layout-controls'
import { profileLabel } from '../profiles/label'
import { Toggle } from '../settings/controls'
import { useConfigReady, useConfigValue } from '../settings/fields'
import { pendingKey } from '../settings/store'
import { Codicon } from '../ui/icon'
import { screenKey, screenPoint, startedScreenTool } from './screen'
import { ScreenInstall } from './screen-install'
import { useWorkspace } from './use-workspace'
import './screen.css'

/** Only fresh calls in the visible conversation can reveal this panel. A reset
 * replays running tools, and must not steal the pane back from the user. */
export const useScreenTools = () => {
  const { profiles, workspace, route } = useServices()
  const { local, remote, profile, live } = useWorkspace()
  const enabled = useStore(profiles.state, s =>
    s.value?.profiles.some(p => p.name === profile && p.screen_auto_open),
  )
  useEffect(() => {
    if (!enabled || (!local && !remote) || !live) return undefined
    const { transcript } = live
    let previous = transcript.get()
    return transcript.subscribe(() => {
      const next = transcript.get()
      const started = startedScreenTool(previous, next)
      previous = next
      if (started && route.get().kind === 'session') workspace.screen.open(profile, true)
    })
  }, [enabled, local, remote, live, profile, route, workspace])
  useEffect(() => () => workspace.screen.close(), [workspace])
}

const START = 'bot_desktop.auto_start'

const ScreenStartup = ({ profile, machine }: { readonly profile: string; readonly machine: string }) => {
  const { settings, toasts } = useServices()
  const ready = useConfigReady(profile)
  const { value } = useConfigValue(START, profile)
  const saving = useStore(settings.pending, edits => edits.has(pendingKey(profile, START)))
  useEffect(() => settings.open(profile), [settings, profile])
  if (!ready) return null
  const change = async (checked: boolean) => {
    const result = await settings.write(profile, START, checked)
    if (result.status === 'failed') toasts.show({ kind: 'error', message: result.message })
  }
  const label = 'Start Screen on first use'
  return (
    <div className="screen-startup">
      <span>{label}</span>
      <Toggle label={label} checked={value === true} disabled={saving} onChange={next => void change(next)} />
      <p>
        When {machine} has no display, let this agent start a private one for computer use or a visible
        Chromium window.
      </p>
    </div>
  )
}

export const ScreenPanel = () => {
  const { t, workspace, profiles, backends, bridge, toasts } = useServices()
  const { view } = useGateways(bridge)
  const machine =
    view?.connections.find(item => item.id === backends.connection)?.label ??
    (backends.connection === 'local' ? t.t('commandCenter.thisDevice') : backends.connection)
  const { screen } = workspace
  const state = useStore(screen.view)
  const width = useStore(workspace.layout.fileWidth)
  const agent = useStore(profiles.state, s => s.value?.profiles.find(p => p.name === state?.profile))
  const [large, setLarge] = useState(false)
  if (!state) return null
  const { frame, busy, error } = state
  const status = frame?.status
  const self = status?.control === 'self'
  const other = status?.control === 'other'
  const title =
    (agent ? profileLabel(agent) : state.profile) +
    ' · ' +
    machine +
    ' · ' +
    t.t('plugins.hermesBots.screen.title')
  const keyboard = (event: KeyboardEvent<HTMLImageElement>) => {
    if (!self || event.nativeEvent.isComposing) return
    // Let Chromium deliver the user's native paste gesture. Forwarding the
    // shortcut separately would paste the remote clipboard before this one.
    if (
      ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'v') ||
      (event.shiftKey && event.key === 'Insert')
    )
      return
    const key = screenKey(event.key)
    if (!key) return
    event.preventDefault()
    event.stopPropagation()
    screen.input({ key, pressed: event.type === 'keydown' })
  }
  const pointer = (event: PointerEvent<HTMLImageElement>) => {
    if (!self || !status) return
    event.preventDefault()
    if (event.type === 'pointerdown') {
      event.currentTarget.focus()
      event.currentTarget.setPointerCapture(event.pointerId)
    }
    screen.input({
      ...screenPoint(status, event.currentTarget.getBoundingClientRect(), event.clientX, event.clientY),
      buttons: event.buttons & 7,
    })
  }
  return (
    <aside className="workspace-panel screen-panel" aria-label={title} style={{ width }} data-large={large}>
      {!large && <ResizePane side="files" />}
      <header className="workspace-heading">
        <span title={title}>{title}</span>
        <button
          type="button"
          aria-label={t.t(large ? 'features.library.zoomOut' : 'features.library.zoomIn')}
          onClick={() => setLarge(!large)}
        >
          <Codicon name={large ? 'screen-normal' : 'screen-full'} />
        </button>
        <button type="button" aria-label={t.t('common.close')} onClick={screen.close}>
          <Codicon name="close" />
        </button>
      </header>
      {error ? (
        <div className="workspace-empty">
          <p role="alert">{error}</p>
          <button type="button" onClick={screen.watch}>
            {t.t('plugins.hermesBots.screen.reconnect')}
          </button>
        </div>
      ) : !status ? (
        <div className="workspace-empty">{t.t('plugins.hermesBots.screen.attaching')}</div>
      ) : !status.running ? (
        <div className="workspace-empty">
          <Codicon name="device-desktop" />
          <strong>{t.t('plugins.hermesBots.screen.stoppedTitle')}</strong>
          <p>{status.blocker ?? t.t('plugins.hermesBots.screen.stoppedBody')}</p>
          {status.installable && <ScreenInstall profile={state.profile} onInstalled={screen.watch} />}
          <button
            type="button"
            disabled={busy || Boolean(status.blocker)}
            onClick={() => screen.act('display.start')}
          >
            {t.t('plugins.hermesBots.screen.start')}
          </button>
          <ScreenStartup profile={state.profile} machine={machine} />
        </div>
      ) : (
        <>
          <div className="screen-toolbar">
            <button
              type="button"
              disabled={busy || other}
              onClick={() => screen.act(self ? 'display.lease.release' : 'display.lease.acquire')}
            >
              {t.t(self ? 'plugins.hermesBots.screen.handBack' : 'plugins.hermesBots.screen.takeOver')}
            </button>
            <button type="button" disabled={busy || other} onClick={() => screen.act('display.stop')}>
              Stop screen
            </button>
          </div>
          <div className="screen-stage">
            {frame.jpeg ? (
              <img
                alt={title}
                src={'data:image/jpeg;base64,' + frame.jpeg}
                draggable={false}
                tabIndex={self ? 0 : -1}
                onContextMenu={event => event.preventDefault()}
                onPaste={event => {
                  if (!self || busy || !event.isTrusted || document.activeElement !== event.currentTarget)
                    return
                  event.preventDefault()
                  event.stopPropagation()
                  const text = event.clipboardData.getData('text/plain')
                  if (!text) return
                  const valid = screen.paste(text, () =>
                    toasts.show({ kind: 'success', message: 'Text sent to ' + title }),
                  )
                  if (!valid) toasts.show({ kind: 'error', message: 'Paste plain text up to 256 KiB.' })
                }}
                onKeyDown={keyboard}
                onKeyUp={keyboard}
                onPointerDown={pointer}
                onPointerMove={pointer}
                onPointerUp={pointer}
                onPointerCancel={() => screen.input({ buttons: 0 })}
                onWheel={event => {
                  if (!self || !event.deltaY) return
                  screen.input({
                    ...screenPoint(
                      status,
                      event.currentTarget.getBoundingClientRect(),
                      event.clientX,
                      event.clientY,
                    ),
                    scroll: Math.sign(event.deltaY),
                  })
                }}
              />
            ) : (
              t.t(other ? 'plugins.hermesBots.screen.heroSuppressed' : 'plugins.hermesBots.screen.attaching')
            )}
          </div>
          <footer role="status">
            {t.t(
              self
                ? 'plugins.hermesBots.screen.portalYouControl'
                : other
                  ? 'plugins.hermesBots.screen.portalOtherControls'
                  : 'plugins.hermesBots.screen.portalWatching',
            )}
          </footer>
        </>
      )}
    </aside>
  )
}

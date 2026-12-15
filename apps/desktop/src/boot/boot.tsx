/**
 * The window before its app: the boot screen for the machine's phase, then, once ready, `app`
 * with what the boot built. Only the app window and session windows show boot screens; the small
 * windows (wake cue, pet, Quick Entry) stay blank until ready, as in main.
 */

import { useState, type ReactNode } from 'react'

import type { WindowBasics } from '../app/services'
import { useStore } from '../core/react'
import { WindowControls } from '../ui/window-controls'
import type { Boot } from './driver'
import { InstallChoice, InstallProgress } from './install'
import type { BootState } from './machine'
import { HoldScreen } from './hold'
import { ConnectingScreen, FailureScreen } from './screens'

const SCREEN_WINDOWS = new Set(['main', 'session', 'instance'])

const Screen = <S,>({
  state,
  boot,
  basics,
  onConnectExisting,
}: {
  readonly state: Exclude<BootState<S>, { phase: 'ready' }>
  readonly boot: Boot<S>
  readonly basics: WindowBasics
  readonly onConnectExisting: () => void
}) => {
  const { t, bridge, clock } = basics
  const dark = useStore(basics.look, look => look.theme === 'dark')
  switch (state.phase) {
    case 'connecting':
      if (state.hold !== null) return <HoldScreen bridge={bridge} hold={state.hold} t={t} />
      return state.retrying === null ? (
        <ConnectingScreen step={state.step} t={t} />
      ) : (
        <FailureScreen
          bridge={bridge}
          failure={state.retrying}
          onRepair={() => undefined}
          onRetry={() => undefined}
          retrying
          t={t}
        />
      )
    case 'failed':
      return (
        <FailureScreen
          bridge={bridge}
          failure={state.failure}
          onRepair={() => boot.dispatch({ type: 'install.requested' })}
          onRetry={() => boot.dispatch({ type: 'retry.requested' })}
          retrying={false}
          t={t}
        />
      )
    case 'not-installed':
      return (
        <InstallChoice
          dark={dark}
          onConnectExisting={onConnectExisting}
          onInstall={() => boot.dispatch({ type: 'install.requested' })}
          t={t}
        />
      )
    case 'installing':
    case 'install-ended':
      return (
        <InstallProgress
          bridge={bridge}
          clock={clock}
          dark={dark}
          install={state.install}
          onCancel={() => boot.dispatch({ type: 'install.cancel' })}
          onClose={() => boot.dispatch({ type: 'install.dismissed' })}
          onRetry={() => boot.dispatch({ type: 'install.requested' })}
          t={t}
        />
      )
  }
}

export const BootRoot = <S,>({
  boot,
  basics,
  app,
  remote,
}: {
  readonly boot: Boot<S>
  readonly basics: WindowBasics
  readonly app: (value: S) => ReactNode
  /** The "connect to an existing Hermes" form, drawn over the install choice. */
  readonly remote: (back: () => void) => ReactNode
}) => {
  const state = useStore(boot.state)
  const [remoteOpen, setRemoteOpen] = useState(false)
  if (state.phase === 'ready') return app(state.value)
  if (!SCREEN_WINDOWS.has(basics.bridge.boot.window.kind)) return null
  return (
    <>
      {remoteOpen && state.phase === 'not-installed' ? (
        remote(() => setRemoteOpen(false))
      ) : (
        <Screen basics={basics} boot={boot} onConnectExisting={() => setRemoteOpen(true)} state={state} />
      )}
      <WindowControls bridge={basics.bridge} t={basics.t} />
    </>
  )
}

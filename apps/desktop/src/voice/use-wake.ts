import { useEffect, useRef } from 'react'
import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import type { ComposerProps } from '../conversation/chat-view'
import { useStore } from '../core/react'
import { MUTED_KEY } from '../notify/preferences'
import { pick } from '../settings/store'
import { microphoneError } from './microphone'
import { wakeChime } from './wake-cue'

export const useWakeSettings = () => {
  const { settings } = useServices()
  const { profile } = useChatTab()
  const resource = settings.config(profile)
  const config = useStore(resource.state, state => state.value?.values)
  useEffect(() => {
    if (resource.state.get().status === 'idle') void resource.load(profile)
  }, [profile, resource])
  const value = pick(config ?? {}, 'wake_word.phrase')
  const surface = pick(config ?? {}, 'wake_word.surface')
  return {
    enabled: pick(config ?? {}, 'wake_word.enabled') === true,
    eligible: surface !== 'cli' && surface !== 'tui',
    phrase: typeof value === 'string' && value.trim() ? value.trim() : 'hey hermes',
    settings: JSON.stringify(pick(config ?? {}, 'wake_word')),
  }
}

export const useWake = (
  available: boolean,
  live: ComposerProps['live'],
  open: ComposerProps['openForVoice'],
) => {
  const { voice, playback, workspace, bridge, t, route, toasts, prefs } = useServices()
  const { wake } = voice
  const { buffer, profile } = useChatTab()
  const active = useStore(workspace.tabs.active, tab => tab.buffer === buffer)
  const chatting = useStore(route, here => here.kind === 'new-chat' || here.kind === 'session')
  const speaking = useStore(playback.state, current => current !== null)
  const talking = useStore(voice.state, current => current !== null)
  const requested = useStore(wake.requested, target => target === buffer)
  const { enabled, eligible, settings } = useWakeSettings()
  const current = useRef({ live, open })
  current.current = { live, open }
  const ready = available && active && chatting && !speaking && !talking && bridge.boot.window.kind === 'main'
  useEffect(() => {
    if (!ready) return
    const start = () =>
      voice.start({
        owner: buffer,
        profile,
        t,
        open: current.current.open,
        existing: current.current.live,
        wakeCue: state => bridge.send('wake.set', { state }),
      })
    if (requested && wake.requested.get() === buffer) {
      wake.requested.set(null)
      start()
      return
    }
    if (!enabled || !eligible) return
    return wake.arm(
      profile,
      buffer,
      hit => {
        if (workspace.tabs.active.get().buffer !== buffer || voice.state.get() || playback.state.get()) return
        if (prefs.get()[MUTED_KEY] !== 'true') wakeChime()
        if (hit.start_new_session || hit.profile !== profile) {
          workspace.tabs.startIn(hit.profile || profile, null)
          wake.requested.set(workspace.tabs.active.get().buffer)
        } else start()
      },
      error => {
        toasts.show({
          kind: 'error',
          title: t.t('composer.wakeWordLabel'),
          message: microphoneError(error, t),
        })
      },
    )
  }, [
    ready,
    requested,
    enabled,
    eligible,
    profile,
    buffer,
    t,
    settings,
    voice,
    wake,
    workspace,
    playback,
    bridge,
    prefs,
    toasts,
  ])
}

import { Button } from '../ui/button'
import { Check, Loader2, Mic, MicOff, Square, Volume2, X } from 'lucide-react'
import { DropdownMenu } from 'radix-ui'
import { useEffect, type ReactNode } from 'react'

import { useChatTab } from '../app/chat-profile'
import { useServices } from '../app/services'
import type { Dictation } from '../composer/dictation'
import type { ComposerProps } from '../conversation/chat-view'
import { useStore } from '../core/react'
import { MenuEntries, MenuSurface } from '../menus/menu'
import {
  actionsPressedBy,
  bindingsFrom,
  chordOfPress,
  KEYBINDS_PREF,
  typesInFields,
} from '../settings/keymap'
import { usePrefFlag } from '../settings/machine'
import { settingsRoute } from '../settings/tabs'
import { useAgentName } from '../profiles/agent-name'
import { AgentOrb } from '../ui/agent-orb'
import { AUTO_SPEAK } from './options'
import { useLiveStatus } from './live-status'
import { useWake, useWakeSettings } from './use-wake'
import { answerOf } from './reply'
import './controls.css'

/** Read only the transition from a running turn to its answer. Mounting a chat,
 * reconnecting or enabling the preference cannot replay a historical reply. */
const useAutomaticReading = (live: ComposerProps['live']) => {
  const { playback, voice, t, toasts, prefs, workspace, bridge } = useServices()
  const tab = useChatTab()
  useEffect(() => {
    if (live === null) return
    let previous = live.transcript.get()
    return live.transcript.subscribe(() => {
      const t1 = live.transcript.get()
      const { turn, generation } = previous
      previous = t1
      if (
        !turn ||
        !t1.ended.has(turn.id) ||
        generation !== t1.generation ||
        workspace.tabs.active.get().buffer !== tab.buffer ||
        prefs.get()[AUTO_SPEAK] !== 'true' ||
        voice.state.get() ||
        playback.state.get()
      )
        return
      const reply = answerOf(t1, turn.id)
      if (!reply) return
      // Another window showing this chat (the HUD, a pop-out) must not read it a second time; a
      // claim that fails reads it here rather than nowhere (main's ownsAmbientCue).
      void bridge
        .invoke('ambient.claim', { key: `speak:${reply.message}` })
        .catch(() => true)
        .then(owns =>
          owns ? playback.play({ ...reply, profile: tab.profile, source: 'automatic' }) : undefined,
        )
        .catch((error: unknown) =>
          toasts.show({
            kind: 'error',
            title: t.t('assistant.thread.readAloudFailed'),
            message: error instanceof Error ? error.message : String(error),
          }),
        )
    })
  }, [live, tab, playback, t, toasts, voice, prefs, workspace, bridge])
}

export const useVoiceControls = (
  { openForVoice, busy, live }: Pick<ComposerProps, 'openForVoice' | 'busy' | 'live'>,
  dictation: Dictation,
) => {
  const { voice, t, workspace, prefs, bridge, route, playback } = useServices()
  const { buffer, profile } = useChatTab()
  const active = useStore(voice.state, current => current?.owner === buffer)
  const available = !busy && dictation.status === 'idle'
  const toggle = () => {
    if (active) voice.end()
    else if (available) voice.start({ owner: buffer, profile, open: openForVoice, existing: live, t })
  }
  useAutomaticReading(live)
  useWake(available, live, openForVoice)
  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      const here = route.get()
      if (
        event.defaultPrevented ||
        event.isComposing ||
        event.repeat ||
        workspace.tabs.active.get().buffer !== buffer ||
        (here.kind !== 'new-chat' && here.kind !== 'session')
      )
        return
      if (event.key === 'Escape' && (active || playback.state.get() || dictation.status !== 'idle')) {
        event.preventDefault()
        if (active) voice.end()
        else if (dictation.status !== 'idle') dictation.cancel()
        else playback.stop()
        return
      }
      const chord = chordOfPress(event, bridge.boot.platform)
      if (!chord || (typesInFields(chord) && event.target !== document.body)) return
      const actions = actionsPressedBy(chord, bindingsFrom(prefs.get()[KEYBINDS_PREF]))
      if (actions.includes('composer.voice')) toggle()
      else if (!active && actions.includes('composer.dictate')) dictation.toggle()
      else return
      event.preventDefault()
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  })
  return { active, available, toggle }
}

export const VoiceStrip = () => {
  const { t, voice } = useServices()
  const { profile } = useChatTab()
  const agent = useAgentName(profile)
  const active = useStore(voice.state)
  if (!active) return null
  const { phase, muted } = active
  const label =
    muted && (phase === 'opening' || phase === 'listening' || phase === 'transcribing')
      ? t.t('composer.hermesMuted', { agent })
      : phase === 'opening' || phase === 'listening'
        ? t.t('composer.hermesListening', { agent })
        : phase === 'speaking'
          ? t.t('composer.hermesTalking', { agent })
          : t.t(`composer.${phase}`)
  const mute = t.t(muted ? 'composer.unmuteMic' : 'composer.muteMic')
  const stop = phase === 'listening' ? t.t('composer.stopListening') : t.t('composer.stopShort')
  const canStop =
    (phase === 'listening' && !muted) || ['speaking', 'preparingAudio', 'thinking'].includes(phase)
  return (
    <div className="voice-strip" data-phase={phase} data-muted={muted}>
      <AgentOrb className="voice-avatar" profile={profile} />
      <span aria-live="polite" className="voice-label" role="status">
        {active.partial || label}
      </span>
      {phase === 'transcribing' || phase === 'opening' || phase === 'preparingAudio' ? (
        <Loader2 aria-hidden className="dictation-spin" size={15} />
      ) : null}
      {canStop && (
        <button aria-label={stop} onClick={voice.stop} title={stop} type="button">
          <Square aria-hidden size={12} fill="currentColor" />
        </button>
      )}
      <button aria-label={mute} aria-pressed={muted} onClick={voice.mute} title={mute} type="button">
        {muted ? <MicOff aria-hidden size={16} /> : <Mic aria-hidden size={16} />}
      </button>
      <button
        aria-label={t.t('composer.endConversation')}
        className="voice-end"
        onClick={voice.end}
        title={t.t('composer.endConversation')}
        type="button"
      >
        <X aria-hidden size={16} />
      </button>
    </div>
  )
}

const VoiceEngine = () => {
  const { t, settings, navigate, toasts } = useServices()
  const { profile } = useChatTab()
  const status = useLiveStatus(profile)
  if (!status) return null
  const change = async (mode: string) => {
    if (mode === status.mode || (mode !== 'gpt-live' && mode !== 'chained')) return
    const result = await settings.write(profile, 'voice.voice_chat_mode', mode)
    if (result.status === 'failed')
      toasts.show({ kind: 'error', title: t.t('composer.voiceEngineChangeFailed'), message: result.message })
  }
  return (
    <>
      <DropdownMenu.Label className="voice-engine-label">{t.t('composer.voiceEngine')}</DropdownMenu.Label>
      <DropdownMenu.RadioGroup value={status.mode} onValueChange={next => void change(next)}>
        {(['chained', 'gpt-live'] as const).map(mode => (
          <DropdownMenu.RadioItem
            className="menu-item"
            disabled={mode === 'gpt-live' && !status.available}
            key={mode}
            value={mode}
          >
            <span aria-hidden className="menu-icon">
              <DropdownMenu.ItemIndicator>
                <Check size={14} />
              </DropdownMenu.ItemIndicator>
            </span>
            <span className="menu-label">
              {t.t(mode === 'chained' ? 'composer.voiceEngineChained' : 'composer.voiceEngineLive')}
            </span>
          </DropdownMenu.RadioItem>
        ))}
      </DropdownMenu.RadioGroup>
      {!status.available && (
        <DropdownMenu.Item
          className="menu-item"
          onSelect={() => {
            settings.scope.set(profile)
            navigate(settingsRoute('config:voice'))
          }}
        >
          {t.t('composer.voiceEngineLiveNeedsKey')}
        </DropdownMenu.Item>
      )}
      <DropdownMenu.Separator className="menu-separator" />
    </>
  )
}

export const VoiceItems = () => {
  const { t, navigate, settings, toasts } = useServices()
  const wake = useWakeSettings()
  const { profile } = useChatTab()
  const [auto, setAuto] = usePrefFlag(AUTO_SPEAK, false)
  const setWake = async (enabled: boolean) => {
    const result = await settings.write(profile, 'wake_word.enabled', enabled)
    if (result.status === 'failed')
      toasts.show({ kind: 'error', title: t.t('composer.wakeWordLabel'), message: result.message })
  }
  return (
    <MenuEntries
      entries={[
        {
          kind: 'check',
          key: 'auto',
          label: t.t('composer.speakReplies'),
          checked: auto,
          icon: <Volume2 aria-hidden className="menu-icon" size={15} />,
          onChange: setAuto,
        },
        {
          kind: 'check',
          key: 'wake',
          label: t.t('composer.wakeWord', { phrase: wake.phrase }),
          checked: wake.enabled,
          icon: <Mic aria-hidden className="menu-icon" size={15} />,
          onChange: enabled => void setWake(enabled),
        },
        { kind: 'separator', key: 'separator' },
        {
          kind: 'item',
          key: 'settings',
          icon: 'settings-gear',
          label: t.t('composer.voiceSettings'),
          more: true,
          onSelect: () => {
            settings.scope.set(profile)
            navigate(settingsRoute('config:voice'))
          },
        },
      ]}
    />
  )
}

export const VoiceOptionsMenu = ({
  className,
  children,
  engine = false,
}: {
  readonly className: string
  readonly children: ReactNode
  readonly engine?: boolean
}) => {
  const { t, voice } = useServices()
  const { buffer } = useChatTab()
  const listening = useStore(voice.wake.listening, owner => owner === buffer)
  const { phrase } = useWakeSettings()
  const label = t.t(engine ? 'composer.voiceEngine' : 'composer.voiceOptions')
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <Button
          aria-label={label}
          className={className}
          data-wake-listening={listening}
          size="icon"
          title={listening ? t.t('composer.wakeWordListening', { phrase }) : label}
          type="button"
          variant="ghost"
        >
          {children}
        </Button>
      </DropdownMenu.Trigger>
      <MenuSurface align="end" className="menu-panel" side="top" sideOffset={8}>
        {engine && <VoiceEngine />}
        <VoiceItems />
      </MenuSurface>
    </DropdownMenu.Root>
  )
}

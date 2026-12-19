/** Voice settings belong to the selected profile. The engine picker is closed over
 * available implementations, while a provider's model and voice IDs are open-ended. */
import { composing } from '../../core/ime'
import type { ElevenLabsVoice, Json } from '@hermes/wire'
import { useId, useRef, useState, useEffect } from 'react'
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { useLiveStatus } from '../../voice/live-status'
import { useOpenSettings, useScopedConfig } from '../scope'
import { Codicon } from '../../ui/icon'
import { Choice } from '../controls'
import { FieldRow, fieldLabel, fieldDescription, useConfigValue } from '../fields'
import { SettingRow } from '../row'

type Section = 'stt' | 'tts'

const fields: Record<Section, Record<string, readonly string[]>> = {
  tts: {
    edge: ['voice'],
    elevenlabs: ['voice_id', 'model_id'],
    openai: ['model', 'voice'],
    nous: [],
    xai: [
      'voice_id',
      'language',
      'speed',
      'auto_speech_tags',
      'optimize_streaming_latency',
      'sample_rate',
      'bit_rate',
    ],
    minimax: ['model', 'voice_id'],
    mistral: ['model', 'voice_id'],
    gemini: ['model', 'voice'],
    neutts: ['model', 'device'],
    kittentts: ['model', 'voice'],
    piper: ['voice'],
    deepinfra: ['model', 'voice'],
  },
  stt: {
    local: ['model', 'language', 'unload_after_idle_seconds'],
    groq: ['model'],
    openai: ['model', 'streaming_model'],
    nous: [],
    mistral: ['model'],
    xai: ['model'],
    elevenlabs: ['model_id', 'language_code', 'tag_audio_events', 'diarize'],
    deepinfra: ['model'],
  },
}

const suggestions: Record<string, readonly string[]> = {
  'voice.gpt_live.voice': [
    'marin',
    'cedar',
    'quartz',
    'ripple',
    'vesper',
    'willow',
    'stone',
    'gleam',
    'meridian',
    'bossa',
    'tempo',
    'beacon',
    'delta',
    'cinder',
  ],
  'stt.local.model': ['base', 'tiny', 'small', 'medium', 'large-v3', 'turbo'],
  'stt.groq.model': ['whisper-large-v3-turbo', 'whisper-large-v3'],
  'stt.openai.model': ['whisper-1', 'gpt-4o-mini-transcribe', 'gpt-4o-transcribe', 'gpt-transcribe'],
  'stt.openai.streaming_model': [
    'gpt-live-transcribe',
    'gpt-transcribe',
    'gpt-4o-transcribe',
    'gpt-4o-mini-transcribe',
  ],
  'stt.mistral.model': ['voxtral-mini-latest', 'voxtral-mini-2602'],
  'stt.xai.model': ['grok-voice-transcribe-2.0', 'grok-voice-transcribe-1.0'],
  'tts.openai.model': ['gpt-4o-mini-tts', 'tts-1', 'tts-1-hd'],
  'tts.openai.voice': [
    'alloy',
    'ash',
    'ballad',
    'cedar',
    'coral',
    'echo',
    'fable',
    'marin',
    'nova',
    'onyx',
    'sage',
    'shimmer',
    'verse',
  ],
  'tts.edge.voice': [
    'en-US-AriaNeural',
    'en-US-JennyNeural',
    'en-US-AndrewNeural',
    'en-US-BrianNeural',
    'en-US-GuyNeural',
    'en-GB-SoniaNeural',
  ],
  'tts.xai.voice_id': ['eve'],
  'tts.minimax.model': ['speech-02-hd', 'speech-02-turbo'],
  'tts.mistral.model': ['voxtral-mini-tts-2603'],
  'tts.gemini.model': ['gemini-2.5-flash-preview-tts', 'gemini-2.5-pro-preview-tts'],
  'tts.gemini.voice': [
    'Zephyr',
    'Puck',
    'Charon',
    'Kore',
    'Fenrir',
    'Leda',
    'Orus',
    'Aoede',
    'Callirrhoe',
    'Autonoe',
    'Enceladus',
    'Iapetus',
    'Umbriel',
    'Algieba',
    'Despina',
    'Erinome',
    'Algenib',
    'Rasalgethi',
    'Laomedeia',
    'Achernar',
    'Alnilam',
    'Schedar',
    'Gacrux',
    'Pulcherrima',
    'Achird',
    'Zubenelgenubi',
    'Vindemiatrix',
    'Sadachbia',
    'Sadaltager',
    'Sulafat',
  ],
  'tts.kittentts.model': [
    'KittenML/kitten-tts-nano-0.8-int8',
    'KittenML/kitten-tts-micro-0.8-int8',
    'KittenML/kitten-tts-mini-0.8-int8',
  ],
  'tts.kittentts.voice': ['Jasper'],
  'tts.piper.voice': ['en_US-lessac-medium', 'en_US-amy-medium', 'en_US-ryan-high', 'en_GB-alan-medium'],
  'tts.neutts.model': [
    'neuphonic/neutts-air-q4-gguf',
    'neuphonic/neutts-air-q8-gguf',
    'neuphonic/neutts-air',
  ],
  'tts.neutts.device': ['cpu', 'cuda', 'mps'],
  // The account's own voices, read when the profile has a key (useAccountVoices).
  'tts.elevenlabs.voice_id': [],
  'tts.elevenlabs.model_id': [
    'eleven_v3',
    'eleven_ttv_v3',
    'eleven_multilingual_v2',
    'eleven_turbo_v2',
    'eleven_turbo_v2_5',
    'eleven_flash_v2',
    'eleven_flash_v2_5',
  ],
}

const entries = (value: Json | undefined): Readonly<Record<string, Json>> =>
  value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Readonly<Record<string, Json>>)
    : {}

/** A named command under providers (or a legacy sibling) stays selectable after a
 * switch. A reserved name always runs the built-in, even if a command shadows it. */
export const providerNames = (section: Section, config: Json | undefined, current: string) => {
  const root = entries(config)
  const names = new Set(Object.keys(fields[section]))
  for (const [name, declaration] of Object.entries({ ...root, ...entries(root['providers']) })) {
    const { command, type } = entries(declaration)
    if (
      typeof command !== 'string' ||
      !command.trim() ||
      (type && String(type).trim().toLowerCase() !== 'command')
    )
      continue
    if (name !== name.toLowerCase().trim() || !name || (section === 'stt' && name === 'local_command'))
      continue
    names.add(name)
  }
  if (current) names.add(current)
  return [...names]
}

const fieldKind = (name: string): 'text' | 'switch' | 'number' => {
  if (['tag_audio_events', 'diarize', 'auto_speech_tags'].includes(name)) return 'switch'
  if (
    ['speed', 'optimize_streaming_latency', 'sample_rate', 'bit_rate', 'unload_after_idle_seconds'].includes(
      name,
    )
  )
    return 'number'
  return 'text'
}

/**
 * The ElevenLabs account's own voices (cloned and library ones included) for the voice ID list, when the
 * profile has a key (main's Settings > Voice dynamic list over /api/audio/elevenlabs/voices). Null until
 * read, or when the account cannot be asked: the field stays free text.
 */
const useAccountVoices = (wanted: boolean): readonly ElevenLabsVoice[] | null => {
  const { backends } = useServices()
  const profile = useScopedConfig()
  const [voices, setVoices] = useState<readonly ElevenLabsVoice[] | null>(null)
  useEffect(() => {
    if (!wanted) return
    let live = true
    void backends
      .client(profile)
      .then(client => client.call('voice.elevenlabs_voices'))
      .then(found => live && setVoices(found.available ? found.voices : null))
      .catch(() => live && setVoices(null))
    return () => {
      live = false
    }
  }, [wanted, backends, profile])
  return voices
}

/** Native datalist keyboard navigation and a plain input for a new or cloned voice ID. */
export const VoiceId = ({ name }: { readonly name: string }) => {
  const { t } = useServices()
  const account = useAccountVoices(name === 'tts.elevenlabs.voice_id')
  const input = useRef<HTMLInputElement>(null)
  const id = useId()
  const { value, set } = useConfigValue(name)
  const model = useConfigValue('tts.openai.model').value
  const choices = suggestions[name] ?? []
  const options =
    name === 'tts.openai.voice' && (model === 'tts-1' || model === 'tts-1-hd')
      ? choices.filter(item => !['ballad', 'cedar', 'marin', 'verse'].includes(item))
      : choices
  const shown = typeof value === 'string' ? value : ''
  const [draft, setDraft] = useState(shown)
  useEffect(() => setDraft(shown), [shown])
  const label = fieldLabel(t, { key: name })
  return (
    <SettingRow
      label={label}
      description={fieldDescription(t, { key: name })}
      control={
        <div className="s-combo">
          <input
            ref={input}
            aria-label={label}
            autoComplete="off"
            className="s-input"
            list={id}
            onBlur={() => {
              if (draft !== shown) set(draft)
            }}
            onChange={event => setDraft(event.target.value)}
            onKeyDown={event => {
              if (event.key === 'Enter' && !composing(event.nativeEvent)) event.currentTarget.blur()
            }}
            placeholder={t.t('settings.config.notSet')}
            value={draft}
          />
          <datalist id={id}>
            {account
              ? account.map(voice => (
                  <option key={voice.voice_id} value={voice.voice_id} label={voice.label} />
                ))
              : options.map(option => <option key={option} value={option} />)}
          </datalist>
          <button
            aria-label={t.t('settings.config.showOptions')}
            className="s-combo-toggle"
            onClick={() => {
              input.current?.focus()
              input.current?.showPicker()
            }}
            type="button"
          >
            <Codicon name="chevron-down" />
          </button>
        </div>
      }
    />
  )
}

export const VoiceProvider = ({ section }: { readonly section: Section }) => {
  const { t } = useServices()
  const { value: config } = useConfigValue(section)
  const key = section + '.provider'
  const { value, set } = useConfigValue(key)
  const current = typeof value === 'string' ? value.trim().toLowerCase() : ''
  const options = providerNames(section, config, current).map(name => ({ value: name, label: name }))
  if (section === 'stt') options.unshift({ value: '', label: 'Auto' })
  const label = fieldLabel(t, { key })
  const provider = current === 'nous' ? 'openai' : current
  const shown = Object.hasOwn(fields[section], provider) ? (fields[section][provider] ?? []) : []
  return (
    <>
      <SettingRow
        kind="select"
        label={label}
        description={fieldDescription(t, { key })}
        control={
          <Choice label={label} onChange={next => set(next || null)} options={options} value={current} />
        }
      />
      {shown.map(name => {
        const field = section + '.' + provider + '.' + name
        return suggestions[field] ? (
          <VoiceId key={field} name={field} />
        ) : (
          <FieldRow key={field} field={{ key: field, kind: fieldKind(name) }} />
        )
      })}
    </>
  )
}

export const LiveKeyHint = () => {
  const { t, settings } = useServices()
  const openSettings = useOpenSettings()
  const profile = useStore(settings.scope)
  const status = useLiveStatus(profile)
  if (!status || status.available || status.mode !== 'gpt-live') return null
  return (
    <SettingRow
      label={t.t('composer.voiceEngineLiveNeedsKey')}
      description={t.t('notifications.voice.liveUnavailable', {
        reason: t.t('composer.voiceEngineLiveNeedsKey'),
      })}
      control={
        <button className="s-button" type="button" onClick={() => openSettings('providers', 'keys')}>
          {t.t('settings.nav.providerApiKeys')}
        </button>
      }
    />
  )
}

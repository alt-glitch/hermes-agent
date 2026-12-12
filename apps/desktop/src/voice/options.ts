import type { Json } from '@hermes/wire'
import { pick } from '../settings/store'

export const AUTO_SPEAK = 'hermes.desktop.autoSpeakReplies'

const DEFAULT_STOPS = [
  'stop',
  'stop listening',
  'stop it',
  'stop please',
  'please stop',
  'stop stop',
  'that is all',
  "that's all",
  'never mind',
  'nevermind',
  'end conversation',
  'end the conversation',
  'goodbye',
  'good bye',
  'bye',
  'cancel',
]

const normalize = (words: string): string =>
  words
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[\p{P}\s]+/gu, ' ')
    .trim()

/** A whole command, never a substring of a request such as "stop the server". */
export const stopsVoice = (text: string, phrases: readonly string[]): boolean => {
  const words = normalize(text)
  const command = words.replace(/^(?:hey hermes|hermes|ok|okay|hey) /u, '')
  return (
    words !== '' &&
    phrases.some(phrase => {
      const stop = normalize(phrase)
      return stop === words || stop === command
    })
  )
}

export const voiceOptions = (config: Readonly<Record<string, Json>>) => {
  const value = (key: string) => pick(config, `voice.${key}`)
  const positive = (key: string, fallback: number) => {
    const number = value(key)
    return typeof number === 'number' && Number.isFinite(number) && number > 0 ? number : fallback
  }
  const stops = value('stop_phrases')
  const custom = typeof stops === 'string' ? [stops] : Array.isArray(stops) ? stops : ['stop']
  const phrases = custom
    .filter(item => typeof item === 'string' || typeof item === 'number')
    .map(item => String(item).trim())
    .filter(Boolean)
  const silence = positive('silence_duration', 3)
  return {
    // Unchanged backend defaults use the desktop's shorter conversational pause.
    streaming: pick(config, 'stt.streaming') === true,
    silenceMs: silence === 3 ? 1250 : silence * 1000,
    threshold:
      positive('silence_threshold', 200) === 200 ? 0.025 : positive('silence_threshold', 200) / 32768,
    limitMs: positive('max_recording_seconds', 120) * 1000,
    barge: value('barge_in') !== false,
    bargeScale: positive('barge_in_threshold_multiplier', 3) / 3,
    graceMs: value('barge_in_grace_seconds') === 0 ? 0 : positive('barge_in_grace_seconds', 0.5) * 1000,
    stops: phrases.length === 1 && phrases[0]?.toLowerCase() === 'stop' ? DEFAULT_STOPS : phrases,
  }
}
export type VoiceOptions = ReturnType<typeof voiceOptions>

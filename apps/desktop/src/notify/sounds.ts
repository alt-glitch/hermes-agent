/** The variant number is a machine preference shared with earlier desktop installs. */
import { MUTED_KEY } from './preferences'

export const SOUND_KEY = 'hermes.desktop.completionSoundVariantId'

type Note = readonly [
  hertz: number,
  start: number,
  duration: number,
  level: number,
  attack?: number,
  waveform?: OscillatorType,
  glideTo?: number,
]
interface Preset {
  readonly label: string
  readonly notes: readonly Note[]
}

const arpeggio = (
  pitches: readonly number[],
  step: number,
  duration: number,
  waveform: OscillatorType = 'sine',
): Note[] => pitches.map((frequency, index) => [frequency, index * step, duration, 0.015, 0.006, waveform])

const presets: readonly Preset[] = [
  { label: 'None', notes: [] },
  {
    label: 'Two-note comfort',
    notes: [
      [330, 0, 0.22, 0.022, 0.03],
      [262, 0.08, 0.52, 0.03, 0.08],
      [131, 0.08, 0.46, 0.009, 0.1],
    ],
  },
  {
    label: 'Glass ping',
    notes: [
      [1047, 0, 0.55, 0.014, 0.002],
      [659, 0.01, 0.42, 0.008, 0.004],
    ],
  },
  {
    label: 'Soft marimba',
    notes: [
      [659, 0, 0.14, 0.013, 0.004, 'triangle', 784],
      [523, 0.04, 0.74, 0.012, 0.08],
      [392, 0.06, 0.71, 0.006, 0.12],
    ],
  },
  {
    label: 'Tri-tone message',
    notes: [
      [1047, 0, 0.14, 0.019],
      [880, 0.1, 0.16, 0.017],
      [784, 0.2, 0.22, 0.015],
    ],
  },
  {
    label: 'Airy whoosh',
    notes: [
      [4200, 0, 0.28, 0.006, 0.04, 'sine', 900],
      [880, 0.12, 0.35, 0.009, 0.02],
    ],
  },
  {
    label: 'Discovery cluster',
    notes: [
      ...[-14, -5, 0, 7, 12].map((cents): Note => [220 * 2 ** (cents / 1200), 0, 1.4, 0.004, 0.38]),
      [330, 0.1, 1.43, 0.003, 0.45],
    ],
  },
  {
    label: 'Systems online',
    notes: [
      [523, 0, 0.16, 0.017],
      [784, 0.09, 0.28, 0.018],
      [262, 0.09, 0.24, 0.005],
    ],
  },
  {
    label: 'IBM terminal',
    notes: [
      [988, 0, 0.12, 0.012, 0.002, 'square'],
      [659, 0.14, 0.1, 0.009, 0.002, 'square'],
    ],
  },
  {
    label: 'Modem chirp',
    notes: [
      [320, 0, 0.16, 0.01, 0.005, 'triangle', 2200],
      [480, 0.1, 0.12, 0.006, 0.005, 'sine', 1400],
    ],
  },
  { label: 'Wind chimes', notes: arpeggio([784, 1047, 659, 880], 0.075, 0.8) },
  {
    label: 'Singing bowl',
    notes: [
      [220, 0, 2.09, 0.009, 0.58],
      [330, 0.08, 1.94, 0.004, 0.62],
      [439, 0.14, 1.81, 0.003, 0.68],
    ],
  },
  {
    label: 'Harp lift',
    notes: [...arpeggio([523, 659, 784, 1047], 0.05, 0.52), [262, 0.2, 0.94, 0.004, 0.18]],
  },
  {
    label: 'Sonar ping',
    notes: [
      [110, 0, 0.95, 0.015, 0.008],
      [220, 0.42, 0.55, 0.006, 0.01],
    ],
  },
  { label: 'Music box', notes: arpeggio([1319, 1047, 784, 659], 0.095, 0.39, 'triangle') },
]

export const sounds = presets.map(({ label }, index) => ({ value: String(index), label }))

export const soundId = (raw: string | undefined): number => {
  if (raw === 'soft-chime') return 10
  if (raw === 'bell') return 11
  const id = Number(raw)
  return raw?.trim() && Number.isInteger(id) && id >= 0 && id < presets.length ? id : 1
}

export const completionSound = (prefs: Readonly<Record<string, string>>): number =>
  prefs[MUTED_KEY] === 'true' ? 0 : soundId(prefs[SOUND_KEY])

/** Preview ignores automatic mute. Each cue releases its output when its last voice ends. */
export const playSound = async (id: number): Promise<void> => {
  const notes = presets[id]?.notes
  if (!notes?.length || typeof AudioContext === 'undefined') return
  let audio: AudioContext | undefined
  try {
    audio = new AudioContext()
    if (audio.state === 'suspended') await audio.resume()
    const start = audio.currentTime + 0.01
    const ended: Promise<void>[] = []
    for (const [frequency, offset, duration, level, attack = 0.006, waveform = 'sine', glide] of notes) {
      const voice = audio.createOscillator()
      const volume = audio.createGain()
      const at = start + offset
      voice.type = waveform
      voice.frequency.setValueAtTime(frequency, at)
      if (glide) voice.frequency.exponentialRampToValueAtTime(glide, at + duration * 0.8)
      volume.gain.setValueAtTime(0.0001, at)
      volume.gain.exponentialRampToValueAtTime(level, at + attack)
      volume.gain.exponentialRampToValueAtTime(0.0001, at + duration)
      voice.connect(volume)
      volume.connect(audio.destination)
      ended.push(
        new Promise(resolve => {
          voice.addEventListener('ended', () => resolve(), { once: true })
        }),
      )
      voice.start(at)
      voice.stop(at + duration + 0.02)
    }
    await Promise.all(ended)
  } catch {
    // Losing an output device must not interrupt the conversation or settings.
  } finally {
    await audio?.close().catch(() => undefined)
  }
}

/** Windows viewing the same live turn share one cue. Never queue a late replay. */
export const chime = (id: number, turn: string) => {
  if (!id || typeof navigator === 'undefined') return
  if (!navigator.locks) return void playSound(id)
  void navigator.locks
    .request('hermes-completion:' + turn, { ifAvailable: true }, lock => (lock ? playSound(id) : undefined))
    .catch(() => undefined)
}

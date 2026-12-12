import type { WakeState } from '@hermes/desktop-ipc'
import type { ReadStore } from '../core/store'

/** A wake conversation can outlive the composer that heard the phrase. Follow the
 * recording itself through tab promotion, mute, interruption and teardown. */
export const followWake = (
  voice: ReadStore<{ readonly phase: string; readonly muted: boolean } | null>,
  show: (state: WakeState) => void,
) => {
  let previous: WakeState = 'hidden'
  const update = (state: WakeState) => {
    if (previous === state) return
    previous = state
    show(state)
  }
  const refresh = () => {
    const current = voice.get()
    update(!current ? 'hidden' : current.phase === 'listening' && !current.muted ? 'capturing' : 'detected')
  }
  refresh()
  const unsubscribe = voice.subscribe(refresh)
  return () => {
    unsubscribe()
    update('hidden')
  }
}

/** A rising G–C distinguishes wake from the completion sound. An unavailable
 * audio output must never prevent a microphone handoff. */
export const wakeChime = () => {
  try {
    const audio = new AudioContext()
    setTimeout(() => void audio.close().catch(() => undefined), 500)
    void audio.resume().catch(() => undefined)
    const start = audio.currentTime + 0.01
    const note = (at: number, frequency: number, peak: number, length: number) => {
      const sound = audio.createOscillator()
      const volume = audio.createGain()
      sound.frequency.value = frequency
      volume.gain.setValueAtTime(0.0001, at)
      volume.gain.exponentialRampToValueAtTime(peak, at + 0.008)
      volume.gain.exponentialRampToValueAtTime(0.0001, at + length)
      sound.connect(volume).connect(audio.destination)
      sound.start(at)
      sound.stop(at + length + 0.02)
    }
    note(start, 783.99, 0.03, 0.12)
    note(start + 0.1, 1046.5, 0.035, 0.28)
  } catch {
    // Voice still works on an input-only device.
  }
}

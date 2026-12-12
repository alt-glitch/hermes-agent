import type { Playing } from './playback'

interface Span {
  readonly text: string
  readonly from: number
  until: number
}

const POST_PLAYBACK_MS = 3000
const INTERRUPTION_MS = 5000

/** Each conversation keeps only the clips its speaker actually started. Capture
 * the matching text at speech onset, before either playback or recording ends. */
export const recentSpeech = (profile: string) => {
  let recent: Span[] = []
  let playing: Span | null = null
  return {
    observe(current: Playing | null, now: number) {
      if (playing) playing.until = now
      playing = null
      recent = recent.filter(span => now - span.until <= INTERRUPTION_MS)
      if (
        current?.profile === profile &&
        current.source === 'conversation' &&
        current.status === 'speaking'
      ) {
        playing = { text: current.text, from: now, until: Infinity }
        recent.push(playing)
      }
    },
    startedAt: () => playing?.from ?? null,
    echoAt(onset: number, interrupting: boolean): string | null {
      const from = onset - (interrupting ? INTERRUPTION_MS : POST_PLAYBACK_MS)
      return (
        recent
          .filter(span => span.from <= onset && span.until >= from)
          .map(span => span.text)
          .join(' ') || null
      )
    },
  }
}

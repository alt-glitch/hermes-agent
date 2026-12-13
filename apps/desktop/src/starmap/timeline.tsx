/**
 * The playback scrubber, drawn as a constellation: each time bucket scatters a few stars (more for a
 * busier bucket); the unrevealed future is dim, and the revealed past is a bright, twinkling copy
 * clipped at the playhead. The reveal reaches the track as a CSS variable, so playback re-renders
 * nothing.
 */

import { type CSSProperties, memo, type PointerEvent, useCallback, useEffect, useMemo, useRef } from 'react'

import type { ReadStore } from '../core/store'
import { Codicon } from '../ui/icon'
import type { TimeAxis } from './time-axis'

interface Star {
  readonly kind: 'memory' | 'skill'
  readonly left: number
  readonly top: number
  readonly size: number
  readonly opacity: number
  readonly delay: number
  readonly duration: number
}

const LIT = 'opacity-100'
const UNLIT = 'opacity-30'
/** The busiest bucket gets this many stars. */
const MOST_STARS = 7

/** mulberry32: a bucket's stars stay where they are across renders. */
const random = (seed: number): (() => number) => {
  let a = seed >>> 0
  return () => {
    a += 0x6d2b79f5
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

/**
 * A bucket's stars: the count follows the square root of its share of the busiest bucket (so one packed
 * burst does not leave the quiet buckets blank), at least one star of at least 2px, split between
 * skills and memories, jittered within the bucket's slot and drawn toward the midline (main c0b308e1fe).
 */
const starsOf = (axis: TimeAxis): Star[] => {
  const n = Math.max(1, axis.buckets.length)
  const stars: Star[] = []
  axis.buckets.forEach((bucket, i) => {
    if (bucket.total === 0) return
    const share = axis.maxTotal > 0 ? bucket.total / axis.maxTotal : 0
    const count = Math.max(1, Math.round(Math.sqrt(share) * MOST_STARS))
    const skills = Math.round((bucket.skill / bucket.total) * count)
    const next = random(i * 9973 + 7)
    for (let s = 0; s < count; s += 1) {
      const jitter = (next() - 0.5) * (1 / n) * 0.9
      const vertical = (next() + next()) / 2
      stars.push({
        delay: next() * 3,
        duration: 2.4 + next() * 2.6,
        kind: s < skills ? 'skill' : 'memory',
        left: Math.max(0, Math.min(1, (i + 0.5) / n + jitter)) * 100,
        opacity: 0.5 + next() * 0.5,
        size: 2 + Math.round(next() * next() * 2.2),
        top: 12 + vertical * 76,
      })
    }
  })
  return stars
}

export const Timeline = memo(function Timeline({
  axis,
  memoryColor,
  playing,
  reveal,
  ringStops,
  onScrub,
  onTogglePlay,
}: {
  readonly axis: TimeAxis
  /** The memory glyph's colour on the map. */
  readonly memoryColor: string
  readonly playing: boolean
  readonly reveal: ReadStore<number>
  /** Reveal positions where rings appear, drawn as small marks that light up when passed. */
  readonly ringStops: readonly number[]
  readonly onScrub: (reveal: number) => void
  readonly onTogglePlay: () => void
}) {
  const track = useRef<HTMLDivElement | null>(null)
  const dragging = useRef(false)
  const marks = useRef<(HTMLDivElement | null)[]>([])
  const stars = useMemo(() => starsOf(axis), [axis])

  const sync = useCallback(
    (value: number) => {
      const at = Math.max(0, Math.min(1, value))
      track.current?.style.setProperty('--starmap-reveal', String(at))
      track.current?.setAttribute('aria-valuenow', String(Math.round(at * 100)))
      ringStops.forEach((stop, i) => {
        marks.current[i]?.classList.toggle(LIT, stop <= at)
        marks.current[i]?.classList.toggle(UNLIT, stop > at)
      })
    },
    [ringStops],
  )

  useEffect(() => {
    sync(reveal.get())
    return reveal.subscribe(() => sync(reveal.get()))
  }, [reveal, sync])

  const ratioAt = (clientX: number): number => {
    const rect = track.current?.getBoundingClientRect()
    if (!rect || rect.width === 0) return reveal.get()
    return Math.max(0, Math.min(1, (clientX - rect.left) / rect.width))
  }
  const press = (event: PointerEvent<HTMLDivElement>) => {
    dragging.current = true
    event.currentTarget.setPointerCapture(event.pointerId)
    onScrub(ratioAt(event.clientX))
  }
  const move = (event: PointerEvent<HTMLDivElement>) => {
    if (dragging.current) onScrub(ratioAt(event.clientX))
  }
  const release = (event: PointerEvent<HTMLDivElement>) => {
    dragging.current = false
    if (event.currentTarget.hasPointerCapture(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId)
  }
  const colour = (kind: Star['kind']) => (kind === 'skill' ? 'var(--theme-primary)' : memoryColor)

  return (
    <div className="pointer-events-auto flex w-[28rem] max-w-full items-center gap-3 [-webkit-app-region:no-drag]">
      <button
        aria-label={playing ? 'Pause' : 'Play timeline'}
        className="flex size-5 shrink-0 items-center justify-center text-foreground/75 transition-colors hover:text-foreground"
        onClick={onTogglePlay}
        type="button"
      >
        <Codicon name={playing ? 'debug-pause' : 'triangle-right'} size={playing ? '0.8rem' : '0.95rem'} />
      </button>
      <div
        aria-label="Timeline scrubber"
        aria-valuemax={100}
        aria-valuemin={0}
        aria-valuenow={Math.round(reveal.get() * 100)}
        className="relative h-7 min-w-0 flex-1 cursor-pointer select-none touch-none"
        onPointerDown={press}
        onPointerMove={move}
        onPointerUp={release}
        ref={track}
        role="slider"
        style={{ '--starmap-reveal': reveal.get() } as CSSProperties}
        tabIndex={0}
      >
        <div
          aria-hidden
          className="pointer-events-none absolute inset-x-0 top-1/2 -translate-y-1/2 border-t border-dashed border-foreground/5"
        />
        <div aria-hidden className="absolute inset-0">
          {stars.map((star, i) => (
            <div
              className="absolute -translate-x-1/2 -translate-y-1/2 rounded-full"
              key={i}
              style={{
                backgroundColor: colour(star.kind),
                height: star.size,
                left: `${star.left}%`,
                opacity: 0.22,
                top: `${star.top}%`,
                width: star.size,
              }}
            />
          ))}
        </div>
        <div
          aria-hidden
          className="absolute inset-0"
          style={{ clipPath: 'inset(0 calc((1 - var(--starmap-reveal, 1)) * 100%) 0 0)' }}
        >
          {stars.map((star, i) => (
            <div
              className="absolute -translate-x-1/2 -translate-y-1/2 rounded-full"
              key={i}
              style={
                {
                  '--o': star.opacity,
                  animation: `starmap-twinkle ${star.duration}s ease-in-out ${star.delay}s infinite`,
                  backgroundColor: colour(star.kind),
                  height: star.size,
                  left: `${star.left}%`,
                  opacity: star.opacity,
                  top: `${star.top}%`,
                  width: star.size,
                } as CSSProperties
              }
            />
          ))}
        </div>
        <div aria-hidden className="absolute inset-0">
          {ringStops.map((stop, i) => (
            <div
              className={`pointer-events-none absolute top-1/2 size-1 -translate-x-1/2 -translate-y-1/2 rounded-full bg-[var(--theme-primary)] ${UNLIT}`}
              key={i}
              ref={el => {
                marks.current[i] = el
              }}
              style={{ left: `${stop * 100}%` }}
            />
          ))}
        </div>
        <div
          aria-hidden
          className="pointer-events-none absolute inset-y-0 w-0.5 -translate-x-1/2 bg-foreground"
          style={{ left: 'calc(var(--starmap-reveal, 1) * 100%)' }}
        />
      </div>
    </div>
  )
})

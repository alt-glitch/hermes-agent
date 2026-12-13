/**
 * The composer's resting headline (main `composer/portal/portal-placeholder.tsx`): the starter
 * lines hold 9.6s each; the outgoing line fades as a whole while the next rises word by word, so
 * the crossfade never shows an empty composer. Any interaction pins the first line, and motion
 * stays off when the OS asks for reduced motion or the renderer pauses its animations.
 */

import { useEffect, useMemo, useRef, useState } from 'react'

import { useServices } from '../app/services'

const HOLD_MS = 9_600
const EXIT_MS = 300

const motionOff = (): boolean =>
  document.documentElement.hasAttribute('data-renderer-animations-paused') ||
  (typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches)

const useMotionOff = (): boolean => {
  const [off, setOff] = useState(motionOff)
  useEffect(() => {
    const read = () => setOff(motionOff())
    const query =
      typeof window.matchMedia === 'function' ? window.matchMedia('(prefers-reduced-motion: reduce)') : null
    query?.addEventListener('change', read)
    const observer = new MutationObserver(read)
    observer.observe(document.documentElement, { attributeFilter: ['data-renderer-animations-paused'] })
    return () => {
      query?.removeEventListener('change', read)
      observer.disconnect()
    }
  }, [])
  return off
}

export interface Placeholder {
  /** The phrase fading out, drawn until its exit ends. */
  readonly leaving: string | null
  /** The phrase entering word by word. */
  readonly phrase: string
  readonly animated: boolean
}

/** `scope` restarts the rotation (another chat); `stopped` pins the first line. */
export const useCyclingPlaceholder = (agent: string, scope: string, stopped: boolean): Placeholder => {
  const { t } = useServices()
  const off = useMotionOff()
  const phrases = useMemo(() => t.list('composer.portalPlaceholders', { agent }), [t, agent])
  const [index, setIndex] = useState(0)
  const [leaving, setLeaving] = useState<string | null>(null)
  const [cycled, setCycled] = useState(false)
  const at = useRef(0)
  useEffect(() => {
    at.current = 0
    setIndex(0)
    setLeaving(null)
    setCycled(false)
  }, [agent, scope])
  useEffect(() => {
    if (stopped || off || phrases.length < 2) {
      at.current = 0
      setIndex(0)
      setLeaving(null)
      setCycled(false)
      return undefined
    }
    let exit: ReturnType<typeof setTimeout> | undefined
    const interval = setInterval(() => {
      const current = phrases[at.current] ?? phrases[0] ?? ''
      at.current = (at.current + 1) % phrases.length
      setLeaving(current)
      setIndex(at.current)
      setCycled(true)
      clearTimeout(exit)
      exit = setTimeout(() => setLeaving(null), EXIT_MS)
    }, HOLD_MS)
    return () => {
      clearInterval(interval)
      clearTimeout(exit)
    }
  }, [off, phrases, stopped])
  return { animated: !stopped && !off && cycled, leaving, phrase: phrases[index] ?? phrases[0] ?? '' }
}

/** One word of a phrase, with its position (a phrase repeats words; the position is its identity). */
const wordsOf = (phrase: string) => {
  const words = phrase.split(' ')
  return words.map((word, position) => ({
    id: `${position}:${word}`,
    position,
    text: position < words.length - 1 ? `${word} ` : word,
  }))
}

/** Visual only: the editor keeps its own accessible name. */
export const PortalPlaceholder = ({ animated, leaving, phrase }: Placeholder) => (
  <div
    aria-hidden="true"
    className="portal-composer-placeholder"
    data-animated={animated ? '' : undefined}
    data-slot="portal-composer-placeholder"
  >
    {leaving !== null && <span className="portal-composer-placeholder-phrase is-leaving">{leaving}</span>}
    <span className="portal-composer-placeholder-phrase is-entering" key={phrase}>
      {wordsOf(phrase).map(word => (
        <span
          className="portal-composer-placeholder-word"
          key={word.id}
          style={{ ['--word-index' as string]: word.position }}
        >
          {word.text}
        </span>
      ))}
    </span>
  </div>
)

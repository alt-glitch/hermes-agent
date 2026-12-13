/**
 * Whether the Portal composer has left its single row (main
 * `composer/portal/use-portal-composer-grown.ts`): the row grows when the draft wraps and collapses
 * only once the draft fits the remembered one-row width with room to spare, so a draft at the
 * track's edge never flips rows every frame. Attachments always grow it.
 */

import { type RefObject, useEffect, useRef, useState } from 'react'

/** A grown row collapses only when the text is this much narrower than the one-row track. */
const COLLAPSE_HYSTERESIS_PX = 24
/** Midpoint between one and two wrapped lines, measured inside vertical padding. */
const WRAP_LINE_FACTOR = 1.5
/** Sub-pixel rounding headroom above the editor's min-height floor. */
const MIN_HEIGHT_HEADROOM_PX = 2

const wrapThresholdPx = (style: CSSStyleDeclaration, lineHeight: number): number => {
  const paddingY = (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0)
  const borderY = (parseFloat(style.borderTopWidth) || 0) + (parseFloat(style.borderBottomWidth) || 0)
  const minHeight = parseFloat(style.minHeight) || 0
  const minScrollHeight =
    style.boxSizing === 'content-box' ? minHeight + paddingY : Math.max(0, minHeight - borderY)
  return Math.max(
    paddingY + lineHeight * WRAP_LINE_FACTOR,
    minScrollHeight > 0 ? minScrollHeight + MIN_HEIGHT_HEADROOM_PX : 0,
  )
}

/** The track width with a classic scrollbar added back (a capped editor narrows as it scrolls). */
const trackWidth = (editor: HTMLElement, style: CSSStyleDeclaration): number => {
  const borderX = (parseFloat(style.borderLeftWidth) || 0) + (parseFloat(style.borderRightWidth) || 0)
  return editor.clientWidth + Math.max(0, editor.offsetWidth - editor.clientWidth - borderX)
}

/** The editor's single-line width for a string, in its own type styles. */
const unwrappedWidth = (editor: HTMLElement, text: string): number => {
  if (!text) return 0
  const style = getComputedStyle(editor)
  const probe = document.createElement('span')
  probe.textContent = text
  Object.assign(probe.style, {
    position: 'absolute',
    visibility: 'hidden',
    whiteSpace: 'pre',
    pointerEvents: 'none',
    fontFamily: style.fontFamily,
    fontSize: style.fontSize,
    fontStyle: style.fontStyle,
    fontWeight: style.fontWeight,
    letterSpacing: style.letterSpacing,
    lineHeight: style.lineHeight,
  })
  document.body.append(probe)
  const width = probe.getBoundingClientRect().width
  probe.remove()
  return width
}

/** `field` holds the editor (`[data-composer-input]`). */
export const useComposerGrown = (field: RefObject<HTMLElement | null>, attachments: number): boolean => {
  const [grown, setGrown] = useState(false)
  const grownNow = useRef(false)
  const singleRow = useRef(0)
  useEffect(() => {
    const editor = field.current?.querySelector<HTMLElement>('[data-composer-input]')
    if (!editor) return undefined
    const apply = (next: boolean) => {
      if (grownNow.current === next) return
      grownNow.current = next
      setGrown(next)
    }
    const measure = () => {
      if (attachments > 0) {
        apply(true)
        return
      }
      const style = getComputedStyle(editor)
      const lineHeight = parseFloat(style.lineHeight) || 0
      const text = editor.textContent ?? ''
      if (!grownNow.current) {
        const width = trackWidth(editor, style)
        if (width > 0) singleRow.current = width
        if (text.trim() && lineHeight > 0 && editor.scrollHeight > wrapThresholdPx(style, lineHeight))
          apply(true)
        return
      }
      if (!text.trim()) {
        apply(false)
        return
      }
      const latched = singleRow.current
      if (
        latched > 0 &&
        !text.includes('\n') &&
        unwrappedWidth(editor, text) <= latched - COLLAPSE_HYSTERESIS_PX
      )
        apply(false)
    }
    measure()
    const resize = new ResizeObserver(measure)
    // A programmatic draft write (a restored draft, clearing) emits no input event.
    const mutations = new MutationObserver(measure)
    resize.observe(editor)
    mutations.observe(editor, { characterData: true, childList: true, subtree: true })
    editor.addEventListener('input', measure)
    return () => {
      resize.disconnect()
      mutations.disconnect()
      editor.removeEventListener('input', measure)
    }
  }, [attachments, field])
  return grown
}

/** This preload runs in an isolated world. Scan a fixed set of visible controls
 * with stable names. No page script, form state, link URLs or field labels. */
import type { GuestControl } from '../ipc/features/browser.ts'

interface TextNode {
  readonly parentElement: Control | null
  readonly data: string
}
interface Control {
  readonly tagName: string
  getAttribute(name: string): string | null
  closest(selector: string): Control | null
  querySelector(selector: string): Control | null
  contains(node: Control | null): boolean
  checkVisibility(options: { visibilityProperty: boolean; opacityProperty: boolean }): boolean
  getBoundingClientRect(): { left: number; right: number; top: number; bottom: number }
}
declare const document: {
  createTreeWalker(root: Control, mask: number): { nextNode(): TextNode | null }
  createRange(): {
    selectNodeContents(node: TextNode): void
    getBoundingClientRect(): { left: number; top: number; right: number; bottom: number }
  }
  querySelectorAll(selector: string): ArrayLike<Control>
  elementFromPoint(x: number, y: number): Control | null
}
declare const innerWidth: number
declare const innerHeight: number
declare const NodeFilter: { readonly SHOW_TEXT: number }

const named = (element: Control) => {
  for (const key of ['data-tour', 'id', 'data-testid']) {
    const value = element.getAttribute(key)
    if (!value || !/^[A-Za-z_][A-Za-z0-9_-]{0,63}$/.test(value)) continue
    const selector = key === 'id' ? '#' + value : '[' + key + '="' + value + '"]'
    if (document.querySelectorAll(selector).length === 1) return selector
  }
  return null
}
const visible = (element: Control) =>
  element.checkVisibility({ visibilityProperty: true, opacityProperty: true })

// innerText can include transparent, clipped or offscreen descendants.
// Sample actual text runs in the viewport, never attributes or input values.
const visibleLabel = (element: Control) => {
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT)
  const range = document.createRange()
  const box = element.getBoundingClientRect()
  const words: string[] = []
  for (let i = 0; i < 32; i++) {
    const node = walker.nextNode()
    if (!node) break
    const parent = node.parentElement
    if (!parent || !visible(parent)) continue
    range.selectNodeContents(node)
    const { left, top, right, bottom } = range.getBoundingClientRect()
    if (
      right - left < 1 ||
      bottom - top < 4 ||
      left < Math.max(0, box.left) ||
      top < Math.max(0, box.top) ||
      right > Math.min(innerWidth, box.right) ||
      bottom > Math.min(innerHeight, box.bottom) ||
      !parent.contains(document.elementFromPoint((left + right) / 2, (top + bottom) / 2))
    )
      continue
    words.push(node.data.slice(0, 80))
  }
  return words.join(' ').trim().replace(/\s+/g, ' ').slice(0, 80)
}

export const collectControls = (): GuestControl[] => {
  const result: GuestControl[] = []
  const candidates = document.querySelectorAll(
    'button,a[href],summary,h1,h2,h3,[role="button"],[role="tab"],[data-tour]',
  )
  const privateElements =
    'form,[form],input,select,textarea,[contenteditable],[hidden],[inert],[aria-hidden="true"]'
  for (let i = 0; i < Math.min(512, candidates.length) && result.length < 64; i++) {
    const element = candidates[i]
    if (
      !element ||
      element.closest(privateElements) ||
      element.querySelector(privateElements) ||
      !visible(element)
    )
      continue
    const box = element.getBoundingClientRect()
    const x = Math.max(0, box.left),
      y = Math.max(0, box.top)
    const width = Math.min(innerWidth, box.right) - x,
      height = Math.min(innerHeight, box.bottom) - y
    if (
      width < 4 ||
      height < 4 ||
      !element.contains(document.elementFromPoint(x + width / 2, y + height / 2))
    )
      continue
    const selector = named(element)
    if (!selector) continue
    const label = visibleLabel(element)
    if (!label) continue
    result.push({
      selector,
      label,
      role: element.tagName.toLowerCase().slice(0, 16),
      x: x / innerWidth,
      y: y / innerHeight,
      width: width / innerWidth,
      height: height / innerHeight,
    })
  }
  return result
}

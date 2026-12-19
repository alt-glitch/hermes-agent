/**
 * Type-to-focus (main's lib/keybinds/composer-focus-keys.ts): a printable key no command takes,
 * pressed on the chat's chrome (the transcript, a row, the empty window), goes to the chat's
 * composer as its first character and the composer keeps the keyboard; `/` does the same and
 * types itself, Enter only focuses. Anything that owns its keys keeps them: a text field, an open
 * dialog, menu, list, popover or overlay page, a terminal or a held remote screen, a page shown in
 * place of the chats, and Space or Enter on a control they activate.
 */

import { placementOf, type Route } from '../app/routes'

// main's OVERLAY_SURFACE: what is open over the chat and takes the keys.
const OVERLAY = [
  '[role="dialog"]',
  '[role="alertdialog"]',
  '[role="menu"]',
  '[role="listbox"]',
  '[data-radix-popper-content-wrapper]',
  '[data-overlay-surface]:not([data-in-tile])',
].join(',')

// main's ENTER_ACTIVATES: controls Space or Enter press.
const ACTIVATES = [
  'a[href]',
  'button',
  'summary',
  'input',
  'textarea',
  'select',
  '[contenteditable=""]',
  '[contenteditable="true"]',
  '[role="button"]',
  '[role="checkbox"]',
  '[role="combobox"]',
  '[role="link"]',
  '[role="menuitem"]',
  '[role="menuitemcheckbox"]',
  '[role="menuitemradio"]',
  '[role="option"]',
  '[role="radio"]',
  '[role="switch"]',
  '[role="tab"]',
  '[role="treeitem"]',
].join(',')

const COMPOSER = '[data-pane-active="true"] [data-composer-input]'

const editable = (target: EventTarget | null): boolean =>
  target instanceof HTMLElement &&
  (target.isContentEditable ||
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement)

/** The printable character `event` types, or null (a modifier, a named key, an IME composition). */
export const typedChar = (event: KeyboardEvent): string | null =>
  event.isComposing || event.metaKey || event.ctrlKey || event.altKey || event.key.length !== 1
    ? null
    : event.key

/** Whatever owns its keys and its paste where `target` is: a text field, a page drawn instead of the chats,
 * anything open over the chat, a terminal (main composerFocusBlockedBySurface, isEditableTarget). */
const ownsInput = (target: EventTarget | null, route: Route): boolean =>
  editable(target) ||
  (route.kind === 'page' && placementOf(route.page) !== 'chat') ||
  document.querySelector(OVERLAY) !== null ||
  // A terminal, and a held remote screen (screen-panel.tsx sends it the keys and the paste).
  (target instanceof Element &&
    target.closest('.workspace-xterm, .workspace-terminal, .screen-stage') !== null)

/** Whether the press may go to the composer instead of where it landed. */
export const composerTakesKey = (event: KeyboardEvent, route: Route): boolean => {
  const { target } = event
  if (event.defaultPrevented || ownsInput(target, route)) return false
  const activates =
    target instanceof Element && target !== document.body && target.closest(ACTIVATES) !== null
  return !((event.key === 'Enter' || event.key === ' ') && activates)
}

/** Focus the shown chat's composer, caret at the end, and type `text` there; false: no composer is shown. */
export const typeIntoComposer = (text: string): boolean => {
  const box = document.querySelector<HTMLElement>(COMPOSER)
  if (box === null) return false
  box.focus()
  const selection = window.getSelection()
  if (selection !== null) {
    const range = document.createRange()
    range.selectNodeContents(box)
    range.collapse(false)
    selection.removeAllRanges()
    selection.addRange(range)
  }
  // The editor reads what an input event leaves in the box, as for a key typed there.
  if (text !== '') document.execCommand('insertText', false, text)
  return true
}

/**
 * Paste-to-focus (main paste-to-focus.ts, 34e4ca14e8): a paste on the chat's chrome is the composer's paste,
 * with the caret at its end: its own handlers take it (images and files attach, a long text goes as a file,
 * text goes in). The clipboard is only readable during the event, so it is handed on at once.
 */
export const pasteIntoComposer = (event: ClipboardEvent, route: Route): void => {
  const data = event.clipboardData
  if (data === null || event.defaultPrevented || ownsInput(event.target, route)) return
  if (!typeIntoComposer('')) return
  event.preventDefault()
  document
    .querySelector(COMPOSER)
    ?.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
}

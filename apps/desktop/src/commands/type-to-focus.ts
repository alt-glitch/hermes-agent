/**
 * Type-to-focus (main's lib/keybinds/composer-focus-keys.ts): a printable key no command takes,
 * pressed on the chat's chrome (the transcript, a row, the empty window), goes to the chat's
 * composer as its first character and the composer keeps the keyboard; `/` does the same and
 * types itself, Enter only focuses. Anything that owns its keys keeps them: a text field, an open
 * dialog, menu, list or popover, a terminal, a page shown in place of the chats, and Space or
 * Enter on a control they activate.
 */

import { placementOf, type Route } from '../app/routes'

// main's OVERLAY_SURFACE: what is open over the chat and takes the keys.
const OVERLAY = [
  '[role="dialog"]',
  '[role="alertdialog"]',
  '[role="menu"]',
  '[role="listbox"]',
  '[data-radix-popper-content-wrapper]',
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

/** Whether the press may go to the composer instead of where it landed. */
export const composerTakesKey = (event: KeyboardEvent, route: Route): boolean => {
  const { target } = event
  if (event.defaultPrevented || editable(target)) return false
  if (route.kind === 'page' && placementOf(route.page) !== 'chat') return false
  if (document.querySelector(OVERLAY) !== null) return false
  if (target instanceof Element && target.closest('.workspace-xterm, .workspace-terminal')) return false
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

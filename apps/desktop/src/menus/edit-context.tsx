/**
 * The right-click menu for text, links and pictures in every window (main's app-context-menu.tsx,
 * its `dom` sections): in a text field, the spell checker's suggestions and Add to dictionary, then
 * Cut, Copy, Paste and Select all; on a link, open it in the external browser or copy its address; on
 * a picture, copy it or its address; on selected text elsewhere, Copy. A surface with a menu of its
 * own (a chat row, the file tree) handles the right-click first and this one stays out of the way.
 *
 * What main's fix history asks of it:
 * - the edit verbs run after the menu has closed and the field has its focus back, or Select all
 *   selects the whole transcript and Cut acts on nothing (the menu holds focus while open);
 * - Select all selects inside the field only, in the page, never Chromium's page-wide command;
 * - Cut and Copy need a selection; Paste is never greyed out on a clipboard probe (that probe reads
 *   empty on Windows while the paste works, #91553);
 * - the spell checker's word and suggestions arrive from main after the menu opened
 *   (`edit.spelling`), and at most five suggestions are listed.
 */

import type { Spelling } from '@hermes/desktop-ipc'
import { DropdownMenu } from 'radix-ui'
import { useEffect, useState } from 'react'

import { openLink } from '../app/open-link'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { createStore } from '../core/store'
import type { MessageKey } from '../i18n/types'
import { MenuEntries, MenuSurface, type MenuEntry } from './menu'
import './edit-context.css'

/** What a right-click landed on (main's `resolveDomTarget`). */
export interface EditTarget {
  /** The text field under the pointer, when the click landed in one. */
  readonly editable: HTMLElement | null
  /** That field's state at the click: text selected in it, and whether it holds any text. */
  readonly field: { readonly selected: boolean; readonly empty: boolean } | null
  /** The enclosing link's address as written; a placeholder `#` is no link. */
  readonly link: string
  readonly onImage: boolean
  readonly imageUrl: string
  /** The selection's text at the moment of the click. */
  readonly selection: string
}

const editableFrom = (element: Element | null): HTMLElement | null => {
  if (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement)
    return element.disabled || element.readOnly ? null : element
  const host = element?.closest('[contenteditable]')
  return host instanceof HTMLElement && host.isContentEditable ? host : null
}

export const resolveTarget = (element: Element | null, selection: string): EditTarget => {
  const href = element?.closest('a[href]')?.getAttribute('href')?.trim() ?? ''
  const image = element?.closest('img')
  const editable = editableFrom(element)
  const form =
    editable instanceof HTMLInputElement || editable instanceof HTMLTextAreaElement ? editable : null
  return {
    editable,
    // Inputs keep their selection on the element; a contenteditable uses the document's.
    field:
      editable === null
        ? null
        : {
            selected: form
              ? (form.selectionStart ?? 0) !== (form.selectionEnd ?? 0)
              : selection.trim() !== '',
            empty: (form ? form.value : (editable.textContent ?? '')) === '',
          },
    link: href === '#' ? '' : href,
    onImage: image instanceof HTMLImageElement,
    imageUrl: image instanceof HTMLImageElement ? image.currentSrc || image.src : '',
    selection: selection.trim(),
  }
}

/** Something this menu can act on: a field, a link, a picture or selected text. */
export const hasEntries = (target: EditTarget): boolean =>
  target.field !== null || target.link !== '' || target.onImage || target.selection !== ''

const WEB = /^(https?|mailto):/i

export interface EditActions {
  /** A Chromium edit command on the page, once the field has its focus back. */
  readonly edit: (action: 'cut' | 'copy' | 'paste' | 'copyImage') => void
  readonly selectAll: () => void
  readonly spell: (action: 'replace' | 'learn', word: string) => void
  readonly copyText: (text: string) => void
  readonly openExternal: (url: string) => void
}

/** The menu's rows, in main's sections and order. */
export const editEntries = (
  target: EditTarget,
  spelling: Spelling | null,
  actions: EditActions,
  t: (key: MessageKey) => string,
  /** Add to dictionary is offered (the page's session holds the dictionary). */
  learn = true,
): MenuEntry[] => {
  const sections: MenuEntry[][] = []
  if (target.link !== '') {
    sections.push([
      ...(WEB.test(target.link)
        ? [
            {
              kind: 'item' as const,
              key: 'link-open-external',
              icon: 'link-external',
              label: t('contextMenu.link.openExternal'),
              onSelect: () => actions.openExternal(target.link),
            },
          ]
        : []),
      {
        kind: 'item',
        key: 'link-copy',
        icon: 'copy',
        label: t('contextMenu.link.copyUrl'),
        onSelect: () => actions.copyText(target.link),
      },
    ])
  }
  if (target.onImage) {
    sections.push([
      {
        kind: 'item',
        key: 'image-copy',
        icon: 'file-media',
        label: t('contextMenu.image.copyImage'),
        onSelect: () => actions.edit('copyImage'),
      },
      ...(target.imageUrl === '' || target.imageUrl.startsWith('data:')
        ? []
        : [
            {
              kind: 'item' as const,
              key: 'image-copy-address',
              icon: 'copy',
              label: t('contextMenu.image.copyImageAddress'),
              onSelect: () => actions.copyText(target.imageUrl),
            },
          ]),
    ])
  }
  const field = target.field
  if (field !== null) {
    if (spelling !== null)
      sections.push([
        ...spelling.suggestions.slice(0, 5).map((suggestion): MenuEntry => ({
          kind: 'item',
          key: `spell-${suggestion}`,
          icon: 'edit',
          label: suggestion,
          onSelect: () => actions.spell('replace', suggestion),
        })),
        ...(learn
          ? [
              {
                kind: 'item' as const,
                key: 'spell-add',
                icon: 'book',
                label: t('contextMenu.edit.addToDictionary'),
                onSelect: () => actions.spell('learn', spelling.word),
              },
            ]
          : []),
      ])
    const selected = field.selected
    sections.push(
      [
        {
          kind: 'item',
          key: 'edit-cut',
          label: t('contextMenu.edit.cut'),
          disabled: !selected,
          onSelect: () => actions.edit('cut'),
        },
        {
          kind: 'item',
          key: 'edit-copy',
          label: t('common.copy'),
          disabled: !selected,
          onSelect: () => actions.edit('copy'),
        },
        {
          kind: 'item',
          key: 'edit-paste',
          label: t('contextMenu.edit.paste'),
          onSelect: () => actions.edit('paste'),
        },
      ],
      [
        {
          kind: 'item',
          key: 'edit-select-all',
          label: t('contextMenu.edit.selectAll'),
          disabled: field.empty,
          onSelect: actions.selectAll,
        },
      ],
    )
  } else if (target.selection !== '') {
    sections.push([
      {
        kind: 'item',
        key: 'selection-copy',
        icon: 'copy',
        label: t('common.copy'),
        onSelect: () => actions.copyText(target.selection),
      },
    ])
  }
  const entries: MenuEntry[] = []
  for (const [index, section] of sections.entries()) {
    if (index > 0) entries.push({ kind: 'separator', key: `separator-${index}` })
    entries.push(...section)
  }
  return entries
}

/** Selects everything in the field, and only there. */
const selectAllIn = (field: HTMLElement): void => {
  if (field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement) {
    field.select()
    return
  }
  const range = document.createRange()
  range.selectNodeContents(field)
  const selection = window.getSelection()
  selection?.removeAllRanges()
  selection?.addRange(range)
}

/** The in-app browser's page under the pointer (an Electron `<webview>`). */
export interface GuestView {
  focus(): void
  cut(): void
  copy(): void
  paste(): void
  selectAll(): void
  replaceMisspelling(word: string): void
  inspectElement(x: number, y: number): void
  getBoundingClientRect(): DOMRect
}

/** What the guest page reported for the click (the webview's `context-menu` params). */
export interface GuestParams {
  readonly x: number
  readonly y: number
  readonly linkURL: string
  readonly srcURL: string
  readonly mediaType: string
  readonly isEditable: boolean
  readonly selectionText: string
  readonly misspelledWord: string
  readonly dictionarySuggestions: readonly string[]
  readonly editFlags: { readonly canCut: boolean; readonly canCopy: boolean; readonly canSelectAll: boolean }
}

/** A guest click as the menu reads it: Chromium's own verdicts stand in for the DOM's. */
export const guestTarget = (params: GuestParams): EditTarget => ({
  editable: null,
  field: params.isEditable
    ? { selected: params.editFlags.canCut || params.editFlags.canCopy, empty: !params.editFlags.canSelectAll }
    : null,
  link: params.linkURL,
  onImage: params.mediaType === 'image',
  imageUrl: params.mediaType === 'image' ? params.srcURL : '',
  selection: params.selectionText.trim(),
})

interface Open {
  readonly x: number
  readonly y: number
  readonly target: EditTarget
  /** Set when the click was in the in-app browser's page, with where it landed inside it. */
  readonly guest: { readonly view: GuestView; readonly x: number; readonly y: number } | null
  /** A guest's spelling comes with its click; a page's arrives later (`edit.spelling`). */
  readonly spelling: Spelling | null
}

const opened = createStore<Open | null>(null)
/** The window's zoom factor (Electron's 1.2 ** level), kept by the mounted menu from the settings. */
let zoom = 1

/**
 * The browser pane hands its page's right-clicks here. `zoom` is the window's zoom factor: the
 * params are window pixels scaled by it (main measured it: (901, 272) arrived as (811, 246) at 0.9).
 */
export const openGuestMenu = (view: GuestView, params: GuestParams): void => {
  const x = params.x / zoom
  const y = params.y / zoom
  const rect = view.getBoundingClientRect()
  opened.set({
    x,
    y,
    target: guestTarget(params),
    guest: { view, x: Math.max(0, Math.round(x - rect.left)), y: Math.max(0, Math.round(y - rect.top)) },
    spelling:
      params.isEditable && params.misspelledWord !== ''
        ? { word: params.misspelledWord, suggestions: params.dictionarySuggestions }
        : null,
  })
}

/** Mounted once per window. */
export const EditContextMenu = () => {
  const services = useServices()
  const { bridge, t } = services
  const open = useStore(opened)
  const setOpen = (next: Open | null): void => opened.set(next)
  const [spelling, setSpelling] = useState<Spelling | null>(null)

  useEffect(() => {
    const onContextMenu = (event: MouseEvent) => {
      // A surface with its own menu (a row, the file tree) took this right-click.
      if (event.defaultPrevented || !(event.target instanceof Element)) return
      const target = resolveTarget(event.target, window.getSelection()?.toString() ?? '')
      if (!hasEntries(target)) return
      event.preventDefault()
      setSpelling(null)
      opened.set({ x: event.clientX, y: event.clientY, target, guest: null, spelling: null })
    }
    window.addEventListener('contextmenu', onContextMenu)
    const off = bridge.on('edit.spelling', setSpelling)
    const level = (zoomLevel: number): void => {
      zoom = 1.2 ** zoomLevel
    }
    void bridge.invoke('settings.get').then(
      settings => level(settings.zoomLevel),
      () => undefined,
    )
    const offZoom = bridge.on('settings.changed', settings => level(settings.zoomLevel))
    return () => {
      window.removeEventListener('contextmenu', onContextMenu)
      off()
      offZoom()
    }
  }, [bridge])

  if (open === null) return null
  const field = open.target.editable
  // The menu holds focus while it is open: give it back to the field first, on the next frame.
  const afterClose = (run: () => void): void => {
    setOpen(null)
    requestAnimationFrame(() => {
      field?.focus()
      run()
    })
  }
  const guest = open.guest
  const actions: EditActions =
    guest === null
      ? {
          edit: action => afterClose(() => bridge.send('edit.run', { action })),
          selectAll: () => afterClose(() => field !== null && selectAllIn(field)),
          spell: (action, word) => afterClose(() => bridge.send('edit.spell', { action, word })),
          copyText: text => bridge.send('clipboard.writeText', { text }),
          openExternal: url => openLink(services, url),
        }
      : {
          // The webview's own commands act on its focused page: focus it first, after the menu closed.
          edit: action =>
            afterClose(() => {
              guest.view.focus()
              // A guest's picture section is not drawn: copying its pixels waits for main to reach it.
              if (action !== 'copyImage') guest.view[action]()
            }),
          selectAll: () =>
            afterClose(() => {
              guest.view.focus()
              guest.view.selectAll()
            }),
          spell: (action, word) =>
            afterClose(() => (action === 'replace' ? guest.view.replaceMisspelling(word) : undefined)),
          copyText: text => bridge.send('clipboard.writeText', { text }),
          openExternal: url => openLink(services, url),
        }
  const entries = editEntries(
    guest === null ? open.target : { ...open.target, onImage: false },
    guest === null ? (field === null ? null : spelling) : open.spelling,
    actions,
    key => t.t(key),
    // A guest's dictionary is its partition's: Add to dictionary waits for main to reach it.
    guest === null,
  )
  if (guest !== null) {
    if (entries.length > 0) entries.push({ kind: 'separator', key: 'separator-inspect' })
    entries.push({
      kind: 'item',
      key: 'guest-inspect',
      icon: 'inspect',
      label: t.t('contextMenu.page.inspectElement'),
      onSelect: () => guest.view.inspectElement(guest.x, guest.y),
    })
  }
  return (
    <DropdownMenu.Root
      key={`${open.x},${open.y}`}
      modal={false}
      onOpenChange={next => next || setOpen(null)}
      open
    >
      <DropdownMenu.Trigger asChild>
        <span aria-hidden className="edit-context-anchor" style={{ left: open.x, top: open.y }} />
      </DropdownMenu.Trigger>
      <MenuSurface align="start" className="edit-context-menu" side="bottom" sideOffset={0}>
        <MenuEntries entries={entries} />
      </MenuSurface>
    </DropdownMenu.Root>
  )
}

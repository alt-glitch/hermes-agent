/**
 * A terminal tab's screen on xterm.js, with main's addons: fit (the grid follows the pane),
 * unicode11 (emoji and CJK widths), web-links (URLs open in the browser), webgl (the renderer,
 * the DOM one standing in when WebGL is unavailable or its context is lost) and serialize (the
 * scrollback as text with its colors). Loaded on demand: `services.ts` imports this file
 * dynamically when the first terminal opens.
 *
 * What the user gets, as main has it (`right-sidebar/terminal/`): its options (VS Code's palette,
 * a 4.5 minimum contrast, a blinking cursor, 1,000 lines of scrollback, the terminal font from
 * settings at 11px over the bundled JetBrains Mono); links open on Ctrl+click (Cmd+click on
 * macOS), so a plain click stays a selection; copy and paste on Ctrl+Shift+C/V (Cmd+C/V on macOS),
 * and a plain Ctrl+C copies when there is a selection and interrupts when there is none; the
 * selection is mirrored into xterm's helper textarea so the Edit menu's Copy finds it.
 */

import '@xterm/xterm/css/xterm.css'

import { FitAddon } from '@xterm/addon-fit'
import { SerializeAddon } from '@xterm/addon-serialize'
import { Unicode11Addon } from '@xterm/addon-unicode11'
import { WebLinksAddon } from '@xterm/addon-web-links'
import { WebglAddon } from '@xterm/addon-webgl'
import { Terminal, type ITheme } from '@xterm/xterm'

import type { PaneScreen, ScreenLook, ScreenOptions } from './screen'
import type { Size } from './terminals'

/** VS Code's integrated-terminal palettes (main's `selection.ts`). */
const DARK: ITheme = {
  foreground: '#cccccc',
  cursor: '#cccccc',
  selectionBackground: '#264f7866',
  black: '#000000',
  red: '#cd3131',
  green: '#0dbc79',
  yellow: '#e5e510',
  blue: '#2472c8',
  magenta: '#bc3fbc',
  cyan: '#11a8cd',
  white: '#e5e5e5',
  brightBlack: '#666666',
  brightRed: '#f14c4c',
  brightGreen: '#23d18b',
  brightYellow: '#f5f543',
  brightBlue: '#3b8eea',
  brightMagenta: '#d670d6',
  brightCyan: '#29b8db',
  brightWhite: '#e5e5e5',
}

const LIGHT: ITheme = {
  foreground: '#333333',
  cursor: '#333333',
  selectionBackground: '#add6ff80',
  black: '#000000',
  red: '#cd3131',
  green: '#00bc00',
  yellow: '#949800',
  blue: '#0451a5',
  magenta: '#bc05bc',
  cyan: '#0598bc',
  white: '#555555',
  brightBlack: '#666666',
  brightRed: '#cd3131',
  brightGreen: '#14ce14',
  brightYellow: '#b5ba00',
  brightBlue: '#0451a5',
  brightMagenta: '#bc05bc',
  brightCyan: '#0598bc',
  brightWhite: '#a5a5a5',
}

const FONT_SIZE = 11
const DEFAULT_FONT = "'JetBrains Mono', 'Cascadia Code', 'SF Mono', Menlo, Consolas, monospace"

/** A family name as typed in settings, or a CSS font stack, ahead of the bundled default. */
export const fontStack = (configured: string): string => {
  const family = configured.trim()
  if (family === '') return DEFAULT_FONT
  const preferred =
    family.includes(',') || /['"]/.test(family)
      ? family
      : `'${family.replaceAll('\\', '\\\\').replaceAll("'", "\\'")}'`
  return `${preferred}, ${DEFAULT_FONT}`
}

export type ClipboardIntent = 'copy' | 'paste' | null

/** Main's (and VS Code's) clipboard chords; with nothing selected Ctrl+C stays an interrupt. */
export const clipboardIntent = (
  event: Pick<KeyboardEvent, 'type' | 'key' | 'altKey' | 'ctrlKey' | 'metaKey' | 'shiftKey'>,
  facts: { readonly selected: boolean; readonly mac: boolean },
): ClipboardIntent => {
  if (event.type !== 'keydown' || event.altKey) return null
  const key = event.key.toLowerCase()
  const copyOrPaste = (): ClipboardIntent =>
    key === 'c' ? (facts.selected ? 'copy' : null) : key === 'v' ? 'paste' : null
  if (facts.mac) return event.metaKey && !event.ctrlKey && !event.shiftKey ? copyOrPaste() : null
  if (!event.ctrlKey || event.metaKey) return null
  if (event.shiftKey) return copyOrPaste()
  return key === 'c' && facts.selected ? 'copy' : null
}

/** The pane's surface (a `color-mix` token) as a color the WebGL renderer can paint. */
const surfaceColor = (host: HTMLElement): string => {
  const probe = document.createElement('div')
  probe.style.cssText = 'position:absolute;width:0;height:0;background:var(--ui-terminal-surface-background)'
  host.append(probe)
  const color = getComputedStyle(probe).backgroundColor
  probe.remove()
  return color
}

export const createScreen = (options: ScreenOptions): PaneScreen => {
  const mac = options.platform === 'darwin'
  const host = document.createElement('div')
  host.style.cssText = 'width:100%;height:100%'
  const linkOpens = (event: MouseEvent): boolean => (mac ? event.metaKey : event.ctrlKey)
  const activate = (event: MouseEvent, uri: string): void => {
    if (linkOpens(event)) options.openLink(uri)
  }
  const look = options.look.get()
  const term = new Terminal({
    allowProposedApi: true,
    altClickMovesCursor: false,
    allowTransparency: false,
    convertEol: false,
    cursorBlink: true,
    fontFamily: fontStack(look.fontFamily),
    fontSize: FONT_SIZE,
    fontWeight: 'normal',
    fontWeightBold: 'bold',
    letterSpacing: 0,
    lineHeight: 1.12,
    linkHandler: { activate },
    macOptionClickForcesSelection: true,
    macOptionIsMeta: true,
    minimumContrastRatio: 4.5,
    scrollback: 1000,
    theme: look.dark ? DARK : LIGHT,
  })
  const fitter = new FitAddon()
  term.loadAddon(fitter)
  term.loadAddon(new SerializeAddon())
  term.loadAddon(new Unicode11Addon())
  term.loadAddon(new WebLinksAddon(activate))
  term.unicode.activeVersion = '11'

  let webgl: WebglAddon | null = null
  let opened = false

  const paint = (next: ScreenLook): void => {
    const palette = next.dark ? DARK : LIGHT
    const surface = opened ? surfaceColor(host) : null
    term.options.theme =
      surface === null ? palette : { ...palette, background: surface, cursorAccent: surface }
    term.options.fontFamily = fontStack(next.fontFamily)
    webgl?.clearTextureAtlas()
  }
  const stopLook = options.look.subscribe(() => paint(options.look.get()))

  const fit = (): void => {
    if (!opened || !host.isConnected || host.clientWidth <= 0 || host.clientHeight <= 0) return
    fitter.fit()
  }

  const loadWebgl = (): void => {
    try {
      const addon = new WebglAddon()
      addon.onContextLoss(() => {
        addon.dispose()
        webgl = null
        term.refresh(0, term.rows - 1)
      })
      term.loadAddon(addon)
      webgl = addon
    } catch {
      // No WebGL here: xterm's DOM renderer draws instead.
      webgl = null
    }
  }

  term.onSelectionChange(() => {
    const textarea = host.querySelector('textarea')
    if (textarea === null) return
    textarea.value = term.getSelection()
    if (textarea.value !== '' && host.contains(document.activeElement)) textarea.select()
  })

  const paste = async (): Promise<void> => {
    const text = await options.readClipboard()
    if (text !== '') term.paste(text)
  }

  term.attachCustomKeyEventHandler(event => {
    if (options.yields(event)) return false
    const intent = clipboardIntent(event, { selected: term.hasSelection(), mac })
    if (intent === null) return true
    event.preventDefault()
    if (intent === 'copy') {
      options.writeClipboard(term.getSelection())
      term.clearSelection()
    } else {
      void paste()
    }
    return false
  })

  return {
    write: data => term.write(data),
    size: (): Size => ({ cols: term.cols, rows: term.rows }),
    onInput: listener => void term.onData(listener),
    onResize: listener => void term.onResize(({ cols, rows }) => listener({ cols, rows })),
    attach: slot => {
      slot.append(host)
      if (!opened) {
        term.open(host)
        opened = true
        paint(options.look.get())
        loadWebgl()
      }
      fit()
      term.refresh(0, term.rows - 1)
    },
    detach: () => host.remove(),
    fit,
    focus: () => term.focus(),
    selection: () => term.getSelection(),
    selectAll: () => term.selectAll(),
    paste: text => term.paste(text),
    dispose: () => {
      stopLook()
      term.dispose()
      host.remove()
    },
  }
}

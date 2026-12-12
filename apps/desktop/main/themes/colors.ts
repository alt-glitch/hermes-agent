/** VS Code themes are JSON with comments and trailing commas. Preserve string contents. */
import { s, terminalPalette } from '@hermes/desktop-ipc'
import { accent, mix } from './contrast.ts'
import { themeFiles } from './archive.ts'

function stripComments(source: string) {
  let quoted = false
  let comma = -1
  let start = 0
  let out = ''
  for (let i = 0; i < source.length; i++) {
    const ch = source[i]
    if (quoted) {
      if (ch === '\\') i++
      else if (ch === '"') quoted = false
      continue
    }
    if (ch === '/' && (source[i + 1] === '/' || source[i + 1] === '*')) {
      out += source.slice(start, i) + ' '
      if (source[i + 1] === '/') {
        while (i < source.length && source[i] !== '\n' && source[i] !== '\r') i++
      } else {
        const close = source.indexOf('*/', i + 2)
        if (close < 0) return ''
        i = close + 1
      }
      start = i + 1
      continue
    }
    if (!ch || /\s/.test(ch)) continue
    if (ch === '"') quoted = true
    if (comma >= 0 && (ch === ']' || ch === '}')) {
      out += source.slice(start, i)
      out = out.slice(0, comma)
      start = i
    }
    comma = ch === ',' ? out.length + i - start : -1
  }
  return out + source.slice(start)
}

const hex = (raw: unknown, backdrop: string) => {
  if (typeof raw !== 'string') return
  const value = raw.trim()
  if (!/^#[0-9a-f]{3,4}$|^#[0-9a-f]{6}([0-9a-f]{2})?$/i.test(value)) return
  const expanded = value.length <= 5 ? '#' + value.slice(1).replace(/./g, digit => digit + digit) : value
  if (expanded.length === 7) return expanded
  return mix(backdrop, expanded, parseInt(expanded.slice(7), 16) / 255)
}

const terminalColors = (colors: s.JsonRecord, background: string) =>
  terminalPalette(slot => {
    if (slot === 'selectionBackground') {
      const raw = colors['terminal.selectionBackground']
      return typeof raw === 'string' && hex(raw, background) ? raw.trim() : undefined
    }
    if (slot === 'cursor')
      return (
        hex(colors['terminalCursor.foreground'], background) ??
        hex(colors['terminalCursor.background'], background)
      )
    if (slot === 'foreground') return hex(colors['terminal.foreground'], background)
    return hex(colors['terminal.ansi' + slot.charAt(0).toUpperCase() + slot.slice(1)], background)
  })

const bright = (value: string) =>
  0.2126 * parseInt(value.slice(1, 3), 16) +
    0.7152 * parseInt(value.slice(3, 5), 16) +
    0.0722 * parseInt(value.slice(5, 7), 16) >
  0.4 * 255

function variant(source: string) {
  const parsed = s.parseJsonText(s.unknown, stripComments(source))
  if (!parsed.ok || !s.isRecord(parsed.value)) return
  const declared = parsed.value['type']
  const type = typeof declared === 'string' ? declared.toLowerCase() : ''
  const colors = parsed.value['colors']
  if (!s.isRecord(colors)) return
  const pick = (base: string, ...keys: string[]) =>
    keys.map(key => hex(colors[key], base)).find(value => value !== undefined)
  const background = pick(
    '#000000',
    'editor.background',
    'editorPane.background',
    'editorGroup.background',
    'sideBar.background',
    'activityBar.background',
  )
  if (!background) return
  const take = (...keys: string[]) => pick(background, ...keys)
  const light =
    type.includes('light') ||
    (!type.includes('dark') && type !== 'hc' && type !== 'hc-black' && bright(background))
  const foreground = take('editor.foreground', 'foreground') ?? (light ? '#161616' : '#ffffff')
  const primary =
    take(
      'button.background',
      'textLink.activeForeground',
      'textLink.foreground',
      'activityBarBadge.background',
      'badge.background',
      'progressBar.background',
      'pickerGroup.foreground',
      'list.highlightForeground',
      'editorLink.activeForeground',
      'focusBorder',
      'tab.activeBorder',
      'statusBarItem.remoteBackground',
    ) ?? foreground
  const popover =
    take(
      'editorWidget.background',
      'dropdown.background',
      'menu.background',
      'quickInput.background',
      'editorSuggestWidget.background',
    ) ?? mix(background, foreground, light ? 0.05 : 0.08)
  const sidebarBackground =
    take('sideBar.background', 'activityBar.background') ?? mix(background, foreground, light ? 0.012 : 0.02)
  return {
    light,
    colors: { background, foreground, ...accent(primary, sidebarBackground), popover, sidebarBackground },
    terminal: terminalColors(colors, background),
  }
}

export async function themeColors(zip: Buffer, signal: AbortSignal) {
  let light: ReturnType<typeof variant>
  let dark: ReturnType<typeof variant>
  for await (const source of themeFiles(zip, signal)) {
    signal.throwIfAborted()
    if (source === null) continue
    const result = variant(source)
    if (!result) continue
    if (result.light) light ??= result
    else dark ??= result
    if (light && dark) break
  }
  const fallback = light ?? dark
  if (!fallback) throw new Error('This extension has no supported color themes.')
  const terminal = light?.terminal ?? dark?.terminal
  const darkTerminal = dark?.terminal ?? light?.terminal
  return {
    colors: (light ?? fallback).colors,
    darkColors: (dark ?? fallback).colors,
    ...(terminal && { terminal }),
    ...(darkTerminal && { darkTerminal }),
  }
}

/** VS Code themes are JSON with comments and trailing commas. Preserve string contents. */
import { s, type PaletteColors } from '@hermes/desktop-ipc'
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

const hex = (value: unknown) => {
  if (typeof value !== 'string') return
  if (/^#[0-9a-f]{3,4}$/i.test(value)) return '#' + value.slice(1, 4).replace(/./g, digit => digit + digit)
  if (/^#[0-9a-f]{6}([0-9a-f]{2})?$/i.test(value)) return value.slice(0, 7)
  return undefined
}

const bright = (value: string) =>
  0.2126 * parseInt(value.slice(1, 3), 16) +
    0.7152 * parseInt(value.slice(3, 5), 16) +
    0.0722 * parseInt(value.slice(5, 7), 16) >
  127.5

function variant(source: string) {
  const parsed = s.parseJsonText(s.unknown, stripComments(source))
  if (!parsed.ok || !s.isRecord(parsed.value)) return
  const type = parsed.value['type']
  const colors = parsed.value['colors']
  if (!s.isRecord(colors)) return
  const take = (...keys: string[]) => keys.map(key => hex(colors[key])).find(value => value !== undefined)
  const background = take('editor.background', 'sideBar.background', 'activityBar.background')
  if (!background) return
  const light =
    type === 'light' ||
    type === 'hc-light' ||
    (type !== 'dark' && type !== 'hc' && type !== 'hc-black' && bright(background))
  const foreground = take('editor.foreground', 'foreground') ?? (light ? '#161616' : '#ffffff')
  const primary =
    take(
      'button.background',
      'textLink.activeForeground',
      'textLink.foreground',
      'activityBarBadge.background',
      'badge.background',
      'progressBar.background',
      'focusBorder',
    ) ?? foreground
  const popover =
    take('editorWidget.background', 'dropdown.background', 'menu.background', 'quickInput.background') ??
    background
  const sidebarBackground = take('sideBar.background', 'activityBar.background') ?? background
  return { light, colors: { background, foreground, primary, popover, sidebarBackground } }
}

export async function themeColors(zip: Buffer, signal: AbortSignal) {
  let light: PaletteColors | undefined
  let dark: PaletteColors | undefined
  for await (const source of themeFiles(zip, signal)) {
    signal.throwIfAborted()
    if (source === null) continue
    const result = variant(source)
    if (!result) continue
    if (result.light) light ??= result.colors
    else dark ??= result.colors
    if (light && dark) break
  }
  const fallback = light ?? dark
  if (!fallback) throw new Error('This extension has no supported color themes.')
  return { colors: light ?? fallback, darkColors: dark ?? fallback }
}

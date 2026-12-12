/** Color seeds from main's Desktop presets. Portal itself uses the shipped CSS tokens. */
import { terminalPalette, type TerminalPalette } from '@hermes/desktop-ipc'
import { isJsonObject, type Json } from '@hermes/wire'

type Colors = readonly [
  background: string,
  foreground: string,
  primary: string,
  primaryForeground: string,
  popover: string,
  sidebarBackground: string,
  ring: string,
]

export interface Skin {
  readonly label: string
  readonly colors: Colors
  readonly darkColors?: Colors | undefined
  readonly terminal?: TerminalPalette | undefined
  readonly darkTerminal?: TerminalPalette | undefined
}

export const presets: Readonly<Record<string, Skin>> = {
  nous: {
    label: 'Nous',
    colors: ['#ffffff', '#1f2328', '#0053fd', '#ffffff', '#ffffff', '#f6f8fa', '#0053fd'],
    darkColors: ['#0d1117', '#e6edf3', '#4a84fe', '#161616', '#161b22', '#010409', '#4a84fe'],
  },
  github: {
    label: 'GitHub',
    colors: ['#ffffff', '#1f2328', '#196d31', '#ffffff', '#ffffff', '#f6f8fa', '#196d31'],
    darkColors: ['#0d1117', '#e6edf3', '#4f9e5e', '#ffffff', '#161b22', '#010409', '#4f9e5e'],
  },
  catppuccin: {
    label: 'Catppuccin',
    colors: ['#eff1f5', '#4c4f69', '#6d2ebf', '#ffffff', '#e6e9ef', '#e6e9ef', '#6d2ebf'],
    darkColors: ['#1e1e2e', '#cdd6f4', '#cba6f7', '#ffffff', '#181825', '#181825', '#cba6f7'],
  },
  everforest: {
    label: 'Everforest',
    colors: ['#fdf6e3', '#5c6a72', '#586b35', '#ffffff', '#fdf6e3', '#fdf6e3', '#586b35'],
    darkColors: ['#2d353b', '#d3c6aa', '#a7c080', '#ffffff', '#2d353b', '#2d353b', '#a7c080'],
  },
  solarized: {
    label: 'Solarized',
    colors: ['#fdf6e3', '#1f1f1f', '#675e34', '#ffffff', '#eee8d5', '#eee8d5', '#675e34'],
    darkColors: ['#002b36', '#839496', '#6ea1c4', '#ffffff', '#001f26', '#001f26', '#6ea1c4'],
  },
  'nous-alt': {
    label: 'Nous Alt',
    colors: ['#F8FAFF', '#17171A', '#0053FD', '#FCFCFC', '#FFFFFF', '#F3F7FF', '#0053FD'],
    darkColors: ['#0D2F86', '#FFE6CB', '#FFE6CB', '#0D2F86', '#123A96', '#09286F', '#FFE6CB'],
  },
  classic: {
    label: 'Classic Hermes',
    colors: ['#f5f5f5', '#2b2109', '#825d02', '#ffffff', '#ebeae9', '#f3f2f2', '#825d02'],
    darkColors: ['#1a1a2e', '#fff8dc', '#ffbf00', '#161616', '#2c2c3c', '#1f1e31', '#ffbf00'],
  },
  midnight: {
    label: 'Midnight',
    colors: ['#08081c', '#ddd6ff', '#ddd6ff', '#08081c', '#0f0f2e', '#06061a', '#8b80e8'],
  },
  ember: {
    label: 'Ember',
    colors: ['#160800', '#ffd8b0', '#ffd8b0', '#160800', '#221008', '#100600', '#d97316'],
  },
  mono: {
    label: 'Mono',
    colors: ['#0e0e0e', '#eaeaea', '#eaeaea', '#0e0e0e', '#181818', '#0a0a0a', '#9a9a9a'],
  },
  noir: {
    label: 'Noir',
    colors: ['#fafafa', '#181818', '#181818', '#fafafa', '#ffffff', '#f4f4f4', '#181818'],
    darkColors: ['#09090b', '#f5f5f5', '#fafafa', '#09090b', '#141416', '#09090b', '#fafafa'],
  },
  slate: {
    label: 'Slate',
    colors: ['#0d1117', '#c9d1d9', '#c9d1d9', '#0d1117', '#1c2128', '#090d13', '#58a6ff'],
  },
  cyberpunk: {
    label: 'Cyberpunk',
    colors: ['#000a00', '#00ff41', '#00ff41', '#000a00', '#001000', '#000600', '#00ff41'],
  },
}

export const builtin = (name: string) => name === 'portal' || Object.hasOwn(presets, name)

const color = (value: Json | undefined) => {
  if (typeof value !== 'string') return null
  if (/^#[\da-f]{6}$/i.test(value)) return value
  if (/^#[\da-f]{3}$/i.test(value)) return '#' + value.slice(1).replace(/./g, digit => digit + digit)
  return null
}

const bright = (hex: string) =>
  0.2126 * parseInt(hex.slice(1, 3), 16) +
    0.7152 * parseInt(hex.slice(3, 5), 16) +
    0.0722 * parseInt(hex.slice(5, 7), 16) >
  127.5
const ink = (hex: string) => (bright(hex) ? '#161616' : '#ffffff')

// A portable theme is data. Never load stylesheets, font URLs or arbitrary CSS from an archive.
const colors = (record: Json | undefined): Colors | undefined => {
  if (!isJsonObject(record)) return undefined
  const background = color(record['background'])
  const foreground = color(record['foreground'])
  const primary = color(record['primary'])
  if (!background || !foreground || !primary) return undefined
  return [
    background,
    foreground,
    primary,
    color(record['primaryForeground']) ?? ink(primary),
    color(record['popover']) ?? background,
    color(record['sidebarBackground']) ?? background,
    color(record['ring']) ?? primary,
  ]
}

const terminal = (record: Json | undefined) => {
  if (!isJsonObject(record)) return
  return terminalPalette(slot => {
    const raw = record[slot]
    if (
      slot === 'selectionBackground' &&
      typeof raw === 'string' &&
      /^#(?:[0-9a-f]{4}|[0-9a-f]{8})$/i.test(raw)
    )
      return raw
    return color(raw) ?? undefined
  })
}

export const userSkin = (theme: Json | undefined): Skin | undefined => {
  if (!isJsonObject(theme) || typeof theme['label'] !== 'string') return undefined
  const base = colors(theme['colors'])
  return (
    base && {
      label: theme['label'],
      colors: base,
      darkColors: colors(theme['darkColors']),
      terminal: terminal(theme['terminal']),
      darkTerminal: terminal(theme['darkTerminal']),
    }
  )
}

export const paletteFor = (skin: Skin, mode: 'light' | 'dark') => {
  // Main synthesizes a light palette for a single-palette skin using its focus ring.
  const ring = skin.colors[6]
  const light: Colors = ['#ffffff', '#161616', ring, ink(ring), '#ffffff', '#fafafa', ring]
  const palette = mode === 'dark' ? (skin.darkColors ?? skin.colors) : skin.darkColors ? skin.colors : light
  const ansi = mode === 'dark' ? (skin.darkTerminal ?? skin.terminal) : (skin.terminal ?? skin.darkTerminal)
  return { palette, terminal: ansi, theme: bright(palette[0]) ? ('light' as const) : ('dark' as const) }
}

export const paintSkin = (root: HTMLElement, palette?: Colors) => {
  root.toggleAttribute('data-custom-skin', !!palette)
  const set = (index: number, ...names: string[]) => {
    const value = palette?.[index]
    for (const name of names) {
      if (value) root.style.setProperty(name, value)
      else root.style.removeProperty(name)
    }
  }
  set(0, '--theme-background-seed', '--dt-background', '--ui-bg-chrome', '--portal-skin-window')
  set(
    1,
    '--ui-base',
    '--theme-foreground',
    '--dt-foreground',
    '--dt-card-foreground',
    '--dt-popover-foreground',
  )
  set(2, '--theme-primary', '--dt-primary')
  set(3, '--dt-primary-foreground')
  set(4, '--dt-card', '--dt-popover', '--ui-bg-elevated')
  set(5, '--ui-bg-sidebar')
  set(6, '--dt-ring', '--dt-midground', '--dt-composer-ring')
}

/** Keep previews and the committed window appearance in sync, including native controls. */
export const paintAppearance = (
  root: HTMLElement,
  look: { readonly palette?: Colors; readonly theme: 'light' | 'dark' },
) => {
  paintSkin(root, look.palette)
  root.classList.toggle('dark', look.theme === 'dark')
  root.style.colorScheme = look.theme
}

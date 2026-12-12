/** Portal's 16 x 16 cyanotype sheet and its eight theme-dependent masks. */
import { isJsonObject, parseJson, type Profile } from '@hermes/wire'

export const AVATARS = 'hermes.desktop.portalAgentAvatars.v1'
export const avatarKey = (connection: string, name: string) =>
  connection === 'local' ? name : connection + ':' + name
export const MASKS = [
  { id: 'blue', at: 240, hex: '#0000f2' },
  { id: 'violet', at: 263, hex: '#6d28d9' },
  { id: 'pink', at: 337, hex: '#b0124f' },
  { id: 'red', at: 0, hex: '#c40d0d' },
  { id: 'orange', at: 23, hex: '#a33f00' },
  { id: 'yellow', at: 60, hex: '#f2f200', light: '#9e7400' },
  { id: 'green', at: 150, hex: '#00f279', light: '#007a3d' },
  { id: 'cyan', at: 180, hex: '#00f2f2', light: '#00696b' },
] as const

type Mask = (typeof MASKS)[number]['id']

export interface Avatar {
  readonly cell: number
  readonly mask: Mask
  readonly inverted: boolean
}

/** FNV-1a over the name: the artwork cell. */
const cellOf = (key: string): number => {
  if (key === 'default' || key === 'hermes') return 30
  let hash = 2166136261
  for (let i = 0; i < key.length; i += 1) {
    hash ^= key.charCodeAt(i)
    hash = Math.imul(hash, 16777619)
  }
  return (hash >>> 0) % 256
}

const hueOf = (key: string): number => {
  if (key === 'default') return 240
  let hash = 0
  for (let i = 0; i < key.length; i += 1) hash = (hash * 31 + key.charCodeAt(i)) >>> 0
  return hash % 360
}

// Older profiles can store an HSL hue or a hex color outside the eight
// swatches. Resolve it to a known mask without interpolating CSS.
function hue(color: string) {
  const hsl = /^hsla?\(\s*(-?\d+(?:\.\d+)?)/.exec(color)
  if (hsl) return ((Number(hsl[1]) % 360) + 360) % 360
  if (!/^#(?:[a-f0-9]{3}|[a-f0-9]{6})$/.test(color)) return 240
  const hex = color.length === 4 ? color.slice(1).replaceAll(/./g, '$&$&') : color.slice(1)
  const value = Number.parseInt(hex, 16)
  const r = value >> 16
  const g = (value >> 8) & 255
  const b = value & 255
  const max = Math.max(r, g, b)
  const span = max - Math.min(r, g, b)
  if (!span) return 240
  const sector = max === r ? (g - b) / span : max === g ? 2 + (b - r) / span : 4 + (r - g) / span
  return (sector * 60 + 360) % 360
}

function maskFor(key: string, raw?: string | null): Mask {
  const color = raw?.trim().toLowerCase()
  const exact = MASKS.find(m => m.id === color || m.hex === color || ('light' in m && m.light === color))
  if (exact) return exact.id
  const angle = color ? hue(color) : hueOf(key)
  const distance = (at: number) => Math.min(Math.abs(at - angle), 360 - Math.abs(at - angle))
  return MASKS.reduce((best, item) => (distance(item.at) < distance(best.at) ? item : best)).id
}

export function avatarFor(
  connection: string,
  name: string,
  profile: Pick<Profile, 'color' | 'shape'> | undefined,
  avatars: string | null,
  localColor: string | null,
): Avatar {
  const key = name.trim() || 'default'
  const local = connection === 'local'
  const saved = parseJson(avatars ?? '')
  const entry = isJsonObject(saved) ? saved[avatarKey(connection, key)] : undefined
  const stored = isJsonObject(entry) ? entry : {}
  const color = typeof stored['color'] === 'string' ? stored['color'] : local ? localColor : null
  const shape = /^orb:(\d{1,3})(:inv)?$/.exec(profile?.shape?.trim() ?? '')
  const synced = shape && Number(shape[1]) < 256
  const index = stored['index']
  const valid = typeof index === 'number' && Number.isInteger(index) && index >= 0 && index < 256
  return {
    cell: synced ? Number(shape[1]) : valid ? index : cellOf(key),
    mask: maskFor(key, profile?.color || color),
    inverted: synced ? !!shape[2] : stored['inverted'] === true,
  }
}

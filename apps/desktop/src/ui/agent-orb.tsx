/**
 * An agent's avatar (main `agent-orb.tsx`): one cell of the cyanotype artwork sheet, picked from
 * the profile's name, under a duotone mask of the profile's colour. The default agent wears cell
 * 30 under the brand blue. Main lets a person pick the cell, mask or a photo; until that setting
 * exists here, every agent wears the one its name gives.
 */

import type { CSSProperties } from 'react'

import './agent-orb.css'

const CELLS = 256
const GRID = 16
const DEFAULT_CELL = 30

/** The mask hues of main's eight swatches (Figma 17032:1351), each at its anchor hue. */
const MASKS = [
  { id: 'blue', at: 240 },
  { id: 'violet', at: 263 },
  { id: 'pink', at: 337 },
  { id: 'red', at: 0 },
  { id: 'orange', at: 23 },
  { id: 'yellow', at: 60 },
  { id: 'green', at: 150 },
  { id: 'cyan', at: 180 },
] as const

type MaskId = (typeof MASKS)[number]['id']

const isDefault = (key: string): boolean => key === '' || key === 'default' || key === 'hermes'

/** FNV-1a over the name: the artwork cell. */
const cellOf = (key: string): number => {
  if (isDefault(key)) return DEFAULT_CELL
  let hash = 2166136261
  for (let i = 0; i < key.length; i += 1) {
    hash ^= key.charCodeAt(i)
    hash = Math.imul(hash, 16777619)
  }
  return (hash >>> 0) % CELLS
}

/** The profile's tag hue (main's `profileColor`: a 31-multiplier string hash mod 360). */
const hueOf = (key: string): number => {
  let hash = 0
  for (let i = 0; i < key.length; i += 1) hash = (hash * 31 + key.charCodeAt(i)) >>> 0
  return hash % 360
}

const distance = (a: number, b: number): number => {
  const d = Math.abs(a - b) % 360
  return d > 180 ? 360 - d : d
}

const maskOf = (key: string): MaskId => {
  if (key === '' || key === 'default') return 'blue'
  const hue = hueOf(key)
  return MASKS.reduce((best, entry) => (distance(entry.at, hue) < distance(best.at, hue) ? entry : best)).id
}

export const AgentOrb = ({
  profile,
  className,
}: {
  readonly profile: string | null
  readonly className?: string
}) => {
  const key = (profile ?? '').trim().toLowerCase()
  const cell = cellOf(key)
  const mask = maskOf(key)
  const style: CSSProperties & Readonly<Record<'--orb-x' | '--orb-y' | '--agent-orb-mask', string>> = {
    '--orb-x': `${((cell % GRID) / (GRID - 1)) * 100}%`,
    '--orb-y': `${(Math.floor(cell / GRID) / (GRID - 1)) * 100}%`,
    '--agent-orb-mask': `var(--portal-orb-mask-${mask})`,
  }
  return (
    <span
      aria-hidden
      className={className === undefined ? 'agent-orb' : `agent-orb ${className}`}
      data-avatar-index={cell}
      data-mask={mask}
      style={style}
    >
      <span className="agent-orb-art" />
      <span className="agent-orb-tint" />
    </span>
  )
}

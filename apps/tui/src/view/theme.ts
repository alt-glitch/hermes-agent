/**
 * Colour tokens every view draws with. The values are main's dark palette with its `default`
 * skin (`contracts/tui/INVENTORY.md` §11), carried over as data; `/theme light` and skins swap
 * the whole table.
 */

import type { Line } from '../text/styled'

export interface Theme {
  readonly name: string
  readonly primary: string
  readonly accent: string
  readonly border: string
  readonly text: string
  readonly muted: string
  readonly label: string
  readonly ok: string
  readonly error: string
  readonly warn: string
  readonly prompt: string
  readonly sessionLabel: string
  readonly sessionBorder: string
  readonly statusFg: string
  readonly statusGood: string
  readonly statusWarn: string
  readonly statusBad: string
  readonly statusCritical: string
  readonly completionBg: string
  readonly completionCurrentBg: string
  readonly scrollTrack: string
  readonly scrollThumb: string
  readonly toolSummary: string
  readonly diffAdded: string
  readonly diffRemoved: string
  readonly diffAddedWord: string
  readonly diffRemovedWord: string
  readonly selectionBg: string
  /** The skin laid over this palette (`default`: none). */
  readonly skin: string
  /** What a skin can change besides colours: the name, glyphs, the help title, the art. */
  readonly agentName: string
  /** The banner logo and the panel's hero art, or null for Hermes's own. */
  readonly logo: readonly Line[] | null
  readonly hero: readonly Line[] | null
  readonly promptGlyph: string
  readonly toolGlyph: string
  readonly helpHeader: string
}

export const DARK: Theme = {
  name: 'dark',
  primary: '#ffd700',
  accent: '#ffbf00',
  border: '#cd7f32',
  text: '#fff8dc',
  muted: '#b8860b',
  label: '#daa520',
  ok: '#4caf50',
  error: '#ef5350',
  warn: '#ffa726',
  prompt: '#fff8dc',
  sessionLabel: '#daa520',
  sessionBorder: '#8b8682',
  statusFg: '#c0c0c0',
  statusGood: '#8fbc8f',
  statusWarn: '#ffd700',
  statusBad: '#ff8c00',
  statusCritical: '#ff6b6b',
  completionBg: '#1a1a2e',
  completionCurrentBg: '#333355',
  scrollTrack: '#614b1e',
  scrollThumb: '#ffd700',
  toolSummary: '#c0c0c0',
  diffAdded: '#dcffdc',
  diffRemoved: '#ffdcdc',
  diffAddedWord: '#248a3d',
  diffRemovedWord: '#cf222e',
  selectionBg: '#3a3a55',
  skin: 'default',
  agentName: 'Hermes Agent',
  logo: null,
  hero: null,
  promptGlyph: '❯',
  toolGlyph: '┊',
  helpHeader: '(^_^)? Available Commands',
}

export const LIGHT: Theme = {
  ...DARK,
  name: 'light',
  primary: '#c8961e',
  accent: '#d89b04',
  text: '#5c4718',
  muted: '#b8860b',
  label: '#a97e10',
  ok: '#2e7d32',
  error: '#c62828',
  warn: '#d97706',
  prompt: '#5c4718',
  sessionLabel: '#a97e10',
  statusFg: '#6f6f6f',
  statusGood: '#2e7d32',
  statusWarn: '#c8961e',
  statusBad: '#c2410c',
  statusCritical: '#b91c1c',
  completionBg: '#f5f5f5',
  completionCurrentBg: '#e0d1bf',
  scrollThumb: '#c8961e',
  diffAdded: '#c8f0c8',
  diffRemoved: '#f0c8c8',
  diffAddedWord: '#1b5e20',
  diffRemovedWord: '#b71c1c',
  selectionBg: '#d4e4f7',
}

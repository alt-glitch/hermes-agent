/**
 * The new UI's two palettes. One lamp: gold marks where you are and what is yours (the prompt, your
 * messages' marker, the selected row, the session title); text is neutral; what merely happened
 * (tool output, reasoning, old markers) is grey. Status colours only for status. Skins override.
 */

import { DARK, LIGHT, type Theme } from '../view/theme'

export const NIGHT: Theme = {
  ...DARK,
  name: 'night',
  primary: '#f2c14e',
  accent: '#f2c14e',
  border: '#4a4a4a',
  text: '#d7d7d7',
  muted: '#7d7d7d',
  label: '#ececec',
  prompt: '#f2c14e',
  ok: '#7cbf72',
  warn: '#e0a54a',
  error: '#e06c6c',
  statusFg: '#9a9a9a',
  completionBg: '#202020',
  completionCurrentBg: '#333333',
  scrollTrack: '#2a2a2a',
  scrollThumb: '#6a6a6a',
  toolSummary: '#9a9a9a',
  selectionBg: '#3a3a3a',
}

export const DAY: Theme = {
  ...LIGHT,
  name: 'day',
  primary: '#a8740a',
  accent: '#a8740a',
  border: '#9e9e9e',
  text: '#2b2b2b',
  muted: '#767676',
  label: '#111111',
  prompt: '#a8740a',
  ok: '#2e7d32',
  warn: '#b26a00',
  error: '#c62828',
  statusFg: '#6f6f6f',
  completionBg: '#f2f2f2',
  completionCurrentBg: '#e4e4e4',
  scrollTrack: '#e6e6e6',
  scrollThumb: '#b0b0b0',
  toolSummary: '#6f6f6f',
  selectionBg: '#d4e4f7',
}

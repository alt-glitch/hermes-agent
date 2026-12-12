/** Desktop appearance travels in the original version 1 desktop.json. Every assignment
 * belongs to the new profile. Only the pane tree is a window-wide preference. */
import {
  isJsonArray,
  isJsonObject,
  parseJson,
  type Json,
  type JsonObject,
  type ProfileAppearance,
} from '@hermes/wire'

type Preferences = Readonly<Record<string, string>>
const SKINS = 'hermes-desktop-profile-themes-v1'
const MODES = 'hermes-desktop-profile-modes-v1'
export const COLORS = 'hermes.desktop.profileColors'
const THEMES = 'hermes-desktop-user-themes-v1'
const TREE = 'hermes.desktop.layoutTree.v2'
const BUILTINS = new Set([
  'portal',
  'nous',
  'github',
  'catppuccin',
  'everforest',
  'solarized',
  'nous-alt',
  'classic',
  'midnight',
  'ember',
  'mono',
  'noir',
  'slate',
  'cyberpunk',
])

const record = (prefs: Preferences, key: string): JsonObject => {
  const value = parseJson(prefs[key] ?? '')
  return isJsonObject(value) ? value : {}
}

const setting = (prefs: Preferences, key: string, profile: string): string | null => {
  const value = record(prefs, key)[profile]
  return typeof value === 'string' && value ? value : null
}

export const profileTint = (prefs: Preferences, profile: string): string | null =>
  setting(prefs, COLORS, profile)

export const appearanceFor = (prefs: Preferences, profile: string, portal: boolean): ProfileAppearance => {
  const mode = setting(prefs, MODES, profile) ?? prefs['hermes-desktop-mode-v1']
  const skin =
    setting(prefs, SKINS, profile) ?? prefs['hermes-desktop-theme-v2'] ?? (portal ? 'portal' : 'nous')
  const theme = record(prefs, THEMES)[skin]
  return {
    mode: mode === 'light' || mode === 'dark' ? mode : 'system',
    skin,
    profile_color: profileTint(prefs, profile),
    themes: !BUILTINS.has(skin) && isJsonObject(theme) ? { [skin]: theme } : {},
    layout_tree: parseJson(prefs[TREE] ?? '') ?? null,
  }
}

const validTree = (node: Json, depth = 0): boolean => {
  if (depth > 64 || !isJsonObject(node) || typeof node['id'] !== 'string') return false
  const panes = node['panes']
  if (node['type'] === 'group')
    return (
      isJsonArray(panes) &&
      panes.length > 0 &&
      panes.every(item => typeof item === 'string') &&
      typeof node['active'] === 'string'
    )
  const children = node['children']
  const weights = node['weights']
  return (
    node['type'] === 'split' &&
    (node['orientation'] === 'column' || node['orientation'] === 'row') &&
    isJsonArray(children) &&
    children.length > 0 &&
    isJsonArray(weights) &&
    weights.length === children.length &&
    weights.every(weight => typeof weight === 'number' && weight > 0) &&
    children.every(child => validTree(child, depth + 1))
  )
}

const validTheme = (name: string, theme: Json): boolean => {
  if (
    BUILTINS.has(name) ||
    !isJsonObject(theme) ||
    theme['name'] !== name ||
    typeof theme['label'] !== 'string'
  )
    return false
  const colors = theme['colors']
  return (
    isJsonObject(colors) &&
    ['background', 'foreground', 'primary'].every(key => typeof colors[key] === 'string')
  )
}

export const importAppearance = (
  prefs: Preferences,
  profile: string,
  overlay: ProfileAppearance | null,
): Preferences => {
  const changes: Record<string, string> = {}
  const set = (key: string, value: string | null) => {
    const current = { ...record(prefs, key) }
    if (value === null && !Object.hasOwn(current, profile)) return
    if (value === null) delete current[profile]
    else current[profile] = value
    changes[key] = JSON.stringify(current)
  }
  set(MODES, overlay?.mode ?? null)
  set(COLORS, overlay?.profile_color ?? null)
  const themes = { ...record(prefs, THEMES) }
  const bundle = Object.entries(overlay?.themes ?? {}).filter(([key, theme]) => validTheme(key, theme))
  if (bundle.length > 0) {
    for (const [key, theme] of bundle) themes[key] = theme
    changes[THEMES] = JSON.stringify(themes)
  }
  const skin = overlay?.skin
  set(SKINS, skin && (BUILTINS.has(skin) || Object.hasOwn(themes, skin)) ? skin : null)
  if (overlay !== null && validTree(overlay.layout_tree)) {
    changes[TREE] = JSON.stringify(overlay.layout_tree)
    changes['hermes.desktop.layoutPreset.active'] = 'custom'
  }
  return changes
}

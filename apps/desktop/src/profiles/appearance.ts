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
import type { MarketplaceTheme } from '@hermes/desktop-ipc'
import type { KeyValue } from '../core/kv'
import { MODE_KEY, THEME_KEY } from '../panes/layout'
import { AVATARS, avatarKey } from './avatar'
import { builtin, presets, userSkin, type Skin } from './skins'

type Preferences = Readonly<Record<string, string>>
const GLOBAL_SKIN = 'hermes-desktop-theme-v2'
const SKINS = 'hermes-desktop-profile-themes-v1'
export const MODES = 'hermes-desktop-profile-modes-v1'
export const COLORS = 'hermes.desktop.profileColors'
const THEMES = 'hermes-desktop-user-themes-v1'
const TREE = 'hermes.desktop.layoutTree.v2'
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

const suffix = (prefs: Preferences) => (prefs[MODE_KEY] === 'simple' ? '.portal.simple' : '.portal')

/** On earlier installs users' themes and layout trees lived only in renderer storage.
 * A newer preference, including a cleared record, takes precedence over those copies. */
export const appearancePrefs = (prefs: Preferences, kv: KeyValue): Preferences => {
  const result = { ...prefs }
  for (const key of [
    MODE_KEY,
    THEME_KEY,
    GLOBAL_SKIN,
    MODES,
    SKINS,
    THEMES,
    COLORS,
    AVATARS,
    TREE,
    TREE + '.portal',
    TREE + '.portal.simple',
  ]) {
    const value = prefs[key] ?? kv.get(key)
    if (value !== null) result[key] = value
  }
  return result
}

const assigned = (prefs: Preferences, key: string, fallback: string, name: string) =>
  (name === 'default' ? undefined : setting(prefs, key, name)) ?? prefs[fallback]

export const profileSkin = (prefs: Preferences, profile: string) =>
  assigned(prefs, SKINS, GLOBAL_SKIN, profile) ?? 'portal'

export const resolveSkin = (prefs: Preferences, name: string): Skin | undefined =>
  builtin(name) ? presets[name] : userSkin(record(prefs, THEMES)[name])

export const skinChoices = (prefs: Preferences) => [
  { name: 'portal', label: 'Hermes Portal' },
  ...Object.entries(presets).map(([name, skin]) => ({ name, label: skin.label })),
  ...Object.entries(record(prefs, THEMES)).flatMap(([name, theme]) => {
    const skin = userSkin(theme)
    return !builtin(name) && skin ? [{ name, label: skin.label }] : []
  }),
]

export const profileMode = (prefs: Preferences, profile: string): ProfileAppearance['mode'] => {
  const mode = assigned(prefs, MODES, THEME_KEY, profile)
  return mode === 'light' || mode === 'dark' ? mode : 'system'
}

/** A named profile keeps its own choice. Unassigned profiles inherit the global setting. */
const assign = (prefs: Preferences, profile: string, key: string, fallback: string, value: string) => {
  const changes: Record<string, string> = { [fallback]: value }
  if (profile !== 'default') changes[key] = JSON.stringify({ ...record(prefs, key), [profile]: value })
  return changes
}

export const modeChanges = (prefs: Preferences, profile: string, mode: string) =>
  assign(prefs, profile, MODES, THEME_KEY, mode)
export const skinChanges = (prefs: Preferences, profile: string, skin: string) =>
  assign(prefs, profile, SKINS, GLOBAL_SKIN, skin)

const marketplaceSource = 'VS Code · '

export const installedSkins = (prefs: Preferences) => {
  const installed = new Map<string, string>()
  for (const [name, theme] of Object.entries(record(prefs, THEMES))) {
    const source = isJsonObject(theme) && theme['description']
    if (
      !builtin(name) &&
      typeof source === 'string' &&
      source.startsWith(marketplaceSource) &&
      userSkin(theme)
    )
      installed.set(source.slice(marketplaceSource.length).toLowerCase(), name)
  }
  return installed
}

/** Avoid replacing an unrelated theme with the same display name. */
export const importSkin = (prefs: Preferences, profile: string, theme: MarketplaceTheme) => {
  const themes = record(prefs, THEMES)
  const base =
    'vsc-' +
    (theme.label
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 48) || 'theme')
  let name = base
  for (let counter = 2; Object.hasOwn(themes, name); counter++) name = base + '-' + counter
  const value = {
    name,
    label: theme.label,
    description: marketplaceSource + theme.id,
    colors: theme.colors,
    darkColors: theme.darkColors,
    ...(theme.terminal && { terminal: theme.terminal }),
    ...(theme.darkTerminal && { darkTerminal: theme.darkTerminal }),
  }
  return { ...skinChanges(prefs, profile, name), [THEMES]: JSON.stringify({ ...themes, [name]: value }) }
}

/** A user theme is shared. Retire each reference when its palette is removed. */
export const removeSkin = (prefs: Preferences, name: string) => {
  const themes = { ...record(prefs, THEMES) }
  const changes: Record<string, string> = {}
  if (builtin(name) || !Object.hasOwn(themes, name)) return changes
  delete themes[name]
  changes[THEMES] = JSON.stringify(themes)
  if (prefs[GLOBAL_SKIN] === name) changes[GLOBAL_SKIN] = 'portal'
  const profiles = { ...record(prefs, SKINS) }
  if (Object.values(profiles).includes(name)) {
    for (const [profile, skin] of Object.entries(profiles)) if (skin === name) profiles[profile] = 'portal'
    changes[SKINS] = JSON.stringify(profiles)
  }
  return changes
}

/** The old avatar map is scoped by machine. Themes and rail colors have
 * only ever had local profile names as keys. */
export const moveAppearance = (prefs: Preferences, connection: string, from: string, to?: string) => {
  const changes: Record<string, string> = {}
  const source = avatarKey(connection, from)
  for (const key of connection === 'local' ? [SKINS, MODES, COLORS, AVATARS] : [AVATARS]) {
    const entries = { ...record(prefs, key) }
    if (!Object.hasOwn(entries, source)) continue
    const value = entries[source]
    delete entries[source]
    if (to && value !== undefined) entries[avatarKey(connection, to)] = value
    changes[key] = JSON.stringify(entries)
  }
  return changes
}

export const appearanceFor = (
  prefs: Preferences,
  profile: string,
  color: string | null,
  connection: string,
): ProfileAppearance => {
  const avatar = record(prefs, AVATARS)[avatarKey(connection, profile)]
  const tint = isJsonObject(avatar) && typeof avatar['color'] === 'string' ? avatar['color'] : null
  // Only the local agent owns the window layout and user themes.
  if (connection !== 'local')
    return { mode: 'system', skin: 'portal', themes: {}, layout_tree: null, profile_color: color || tint }
  const skin = profileSkin(prefs, profile)
  const theme = record(prefs, THEMES)[skin]
  return {
    mode: profileMode(prefs, profile),
    skin,
    profile_color: color || tint || profileTint(prefs, profile),
    themes: !builtin(skin) && isJsonObject(theme) ? { [skin]: theme } : {},
    layout_tree: parseJson(prefs[TREE + suffix(prefs)] ?? prefs[TREE] ?? '') ?? null,
  }
}

export const validTree = (node: Json, depth = 0): boolean => {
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
  if (builtin(name) || !isJsonObject(theme) || theme['name'] !== name || typeof theme['label'] !== 'string')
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
  connection: string,
): Preferences => {
  const changes: Record<string, string> = {}
  if (connection !== 'local') {
    const current = { ...record(prefs, AVATARS) }
    const key = avatarKey(connection, profile)
    if (overlay?.profile_color) current[key] = { color: overlay.profile_color }
    else if (Object.hasOwn(current, key)) delete current[key]
    else return changes
    return { [AVATARS]: JSON.stringify(current) }
  }
  const set = (key: string, value: string | null) => {
    const current = { ...record(prefs, key) }
    if (value === null && !Object.hasOwn(current, profile)) return
    if (value === null) delete current[profile]
    else current[profile] = value
    changes[key] = JSON.stringify(current)
  }
  set(MODES, overlay?.mode ?? null)
  set(COLORS, overlay?.profile_color ?? null)
  // An archive is a new identity even if its name used to belong to
  // another agent. Retire that agent's cached artwork and tint together.
  set(AVATARS, null)
  const themes = { ...record(prefs, THEMES) }
  const bundle = Object.entries(overlay?.themes ?? {}).filter(([key, theme]) => validTheme(key, theme))
  if (bundle.length > 0) {
    for (const [key, theme] of bundle) themes[key] = theme
    changes[THEMES] = JSON.stringify(themes)
  }
  const skin = overlay?.skin
  set(SKINS, skin && (builtin(skin) || Object.hasOwn(themes, skin)) ? skin : null)
  if (overlay !== null && validTree(overlay.layout_tree)) {
    const scope = suffix(prefs)
    changes[TREE + scope] = JSON.stringify(overlay.layout_tree)
    changes['hermes.desktop.layoutPreset.active' + scope] = 'custom'
  }
  return changes
}

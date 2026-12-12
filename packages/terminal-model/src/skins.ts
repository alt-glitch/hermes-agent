/** Built-in terminal skins from hermes_cli/skin_engine.py, shared by the TUI and Tern. */
import SKINS from './skins.json'

interface SkinData {
  readonly colors: Readonly<Record<string, string>>
  readonly light_colors: Readonly<Record<string, string>>
  readonly dark_colors: Readonly<Record<string, string>>
  readonly branding: Readonly<Record<string, string>>
  readonly tool_prefix: string
  readonly banner_logo: string
  readonly banner_hero: string
}

const TABLE: Readonly<Record<string, SkinData>> = SKINS

export const SKIN_NAMES: readonly string[] = Object.keys(TABLE)

export function isSkin(name: string): boolean {
  return Object.hasOwn(TABLE, name)
}

export function skinData(name: string) {
  return isSkin(name) ? TABLE[name] : undefined
}

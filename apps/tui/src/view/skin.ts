/**
 * Skins: main's built-in looks (`hermes_cli/skin_engine.py`), carried over as data in `skins.json`,
 * laid over the dark or light palette as main's `fromSkin` lays them (`ui-tui/src/theme.ts`):
 * the skin's polarity block over its colours, then each authored key onto its token. Tones main
 * derives by mixing colours when a skin leaves them out keep the base palette's value. The
 * branding (agent name, prompt glyph, help header), the tool prefix and the banner and hero art
 * (Rich markup in the data) replace the default ones.
 */

import type { Line, Span, Style } from '../text/styled'
import { skinData } from '@hermes/terminal-model/skins'
export { isSkin, SKIN_NAMES } from '@hermes/terminal-model/skins'
import type { Theme } from './theme'

/** Rich markup (`[bold #A3261F]…[/]`, the form main's skin art is written in) as styled lines. */
export function markupLines(markup: string): Line[] {
  if (markup === '') return []
  return markup.split('\n').map(row => {
    const spans: Span[] = []
    const stack: Style[] = [{}]
    let at = 0
    for (const tag of row.matchAll(/\[([^\]]*)\]/g)) {
      const body = tag[1] ?? ''
      const words = body.split(/\s+/).filter(Boolean)
      const known = body === '/' || words.every(w => /^(bold|dim|italic|#[0-9a-fA-F]{6})$/.test(w))
      if (!known) continue
      if ((tag.index ?? 0) > at) spans.push({ text: row.slice(at, tag.index), style: stack.at(-1) ?? {} })
      at = (tag.index ?? 0) + tag[0].length
      if (body === '/') {
        if (stack.length > 1) stack.pop()
        continue
      }
      const style: { -readonly [K in keyof Style]: Style[K] } = { ...stack.at(-1) }
      for (const w of words) {
        if (w.startsWith('#')) style.fg = w.toLowerCase()
        else if (w === 'bold' || w === 'dim' || w === 'italic') style[w] = true
      }
      stack.push(style)
    }
    if (at < row.length) spans.push({ text: row.slice(at), style: stack.at(-1) ?? {} })
    return spans
  })
}

/** What a skin brings (a built-in's row of `skins.json`, or the backend's `skin.get` for any skin). */
export interface SkinLook {
  readonly colors: { readonly [key: string]: string }
  readonly light_colors: { readonly [key: string]: string }
  readonly dark_colors: { readonly [key: string]: string }
  readonly branding: { readonly [key: string]: string }
  readonly tool_prefix: string
  readonly banner_logo: string
  readonly banner_hero: string
}

/** `base` (the dark or light palette) with built-in skin `name` laid over it. Unknown names give `base`. */
export function skinned(base: Theme, name: string): Theme {
  return skinnedWith(base, name, skinData(name))
}

/** `base` with *skin* laid over it, its polarity block (light or dark, as `base` is) over its colours. */
export function skinnedWith(base: Theme, name: string, skin: SkinLook | undefined): Theme {
  if (skin === undefined || name === 'default') return { ...base, skin: name }
  const light = base.name === 'light' || base.name === 'day'
  const colors = { ...skin.colors, ...(light ? skin.light_colors : skin.dark_colors) }
  const c = (...keys: string[]): string | undefined => {
    for (const key of keys) {
      const value = colors[key]
      if (value !== undefined) return value.toLowerCase()
    }
    return undefined
  }
  const branding = skin.branding
  const accent = c('ui_accent', 'banner_accent') ?? base.accent
  return {
    ...base,
    skin: name,
    accent,
    border: c('ui_border', 'banner_border') ?? base.border,
    error: c('ui_error') ?? base.error,
    ok: c('ui_ok') ?? base.ok,
    warn: c('ui_warn') ?? base.warn,
    primary: c('ui_primary', 'banner_title') ?? base.primary,
    prompt: c('prompt', 'banner_text') ?? base.prompt,
    text: c('ui_text', 'banner_text') ?? base.text,
    muted: c('banner_dim') ?? base.muted,
    label: c('ui_label') ?? base.label,
    statusBad: c('status_bar_bad') ?? base.statusBad,
    statusCritical: c('status_bar_critical', 'ui_error') ?? base.statusCritical,
    statusGood: c('status_bar_good', 'ui_ok') ?? base.statusGood,
    statusWarn: c('status_bar_warn', 'ui_warn') ?? base.statusWarn,
    statusFg: c('status_bar_text', 'ui_text', 'banner_text') ?? base.statusFg,
    completionBg: c('completion_menu_bg', 'background') ?? base.completionBg,
    completionCurrentBg: c('completion_menu_current_bg') ?? base.completionCurrentBg,
    sessionLabel: c('session_label', 'banner_dim') ?? base.sessionLabel,
    sessionBorder: c('session_border', 'banner_dim') ?? base.sessionBorder,
    selectionBg: c('selection_bg', 'completion_menu_current_bg') ?? base.selectionBg,
    diffAdded: c('diff_added') ?? base.diffAdded,
    diffRemoved: c('diff_removed') ?? base.diffRemoved,
    diffAddedWord: c('diff_added_word') ?? base.diffAddedWord,
    diffRemovedWord: c('diff_removed_word') ?? base.diffRemovedWord,
    promptGlyph: (branding['prompt_symbol'] ?? '').trim() || base.promptGlyph,
    toolGlyph: skin.tool_prefix || base.toolGlyph,
    helpHeader: branding['help_header'] ?? base.helpHeader,
    agentName: branding['agent_name'] ?? base.agentName,
    logo: skin.banner_logo === '' ? base.logo : markupLines(skin.banner_logo),
    hero: skin.banner_hero === '' ? base.hero : markupLines(skin.banner_hero),
  }
}

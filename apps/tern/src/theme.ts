// Palette and surface tokens from hermes-tern 36190fd, © Nous Research
// (MIT, plugins/hermes-tern/LICENSE). Skin mode leaves muted text to Tern.
import { isSkin, skinData, SKIN_NAMES } from '@hermes/terminal-model/skins'
import type { WireClient } from '@hermes/wire'
import { savePreference, type Theme } from './preferences'

export const THEMES = [
  { id: 'tern', label: 'Tern', detail: 'Use your terminal colors' },
  { id: 'nous', label: 'Nous', detail: 'Warm grays with gold accents' },
  { id: 'skin', label: 'Hermes skin', detail: 'Use the accent and status colors chosen with /skin' },
] as const

const NOUS = {
  '--accent': 'light-dark(#956E00, #F5B820)',
  '--accent-ink': 'light-dark(#956E00, #F5B820)',
  '--bad': 'light-dark(#C93C42, #E5484D)',
  '--sf-c-accent': 'light-dark(#956E00, #F5B820)',
  '--sf-c-error': 'light-dark(#C93C42, #E5484D)',
  '--t1': 'light-dark(#1B1C20, #EDE8DC)',
  '--t2': 'light-dark(#6B675E, #9A968C)',
  '--t3': 'light-dark(#8A867C, #77746D)',
}

function skinColors(name: string) {
  const skin = skinData(name)
  const values: Record<string, string> = {}
  if (!skin) return values
  for (const [key, variables] of Object.entries({
    ui_accent: ['--accent', '--accent-ink', '--sf-c-accent'],
    ui_ok: ['--ok', '--sf-c-success'],
    ui_warn: ['--warn', '--sf-c-warning'],
    ui_error: ['--bad', '--sf-c-error'],
  })) {
    const dark = skin.dark_colors[key] ?? skin.colors[key]
    const light = skin.light_colors[key] ?? skin.colors[key]
    if (light && dark)
      for (const variable of variables) values[variable] = 'light-dark(' + light + ', ' + dark + ')'
  }
  return values
}

export class Colors {
  mode: Theme = 'tern'
  preview: Theme | null = null
  private skin = 'default'
  private revision = 0

  constructor(
    readonly client: WireClient,
    readonly home: string,
    readonly stylesheet: (css: string | null) => void,
  ) {}

  private paint(mode: Theme) {
    const vars = mode === 'nous' ? NOUS : mode === 'skin' ? skinColors(this.skin) : {}
    const lines = Object.entries(vars).map(([key, color]) => key + ': ' + color + ' !important;')
    this.stylesheet(lines.length ? '* {\n' + lines.join('\n') + '\n}' : null)
  }

  async skinCommand(name: string) {
    const key = 'display.skin'
    if (name && !isSkin(name)) throw new Error('Choose a skin from ' + SKIN_NAMES.join(', '))
    const read = ++this.revision
    const { values, revision } = await this.client.call('config.get', { keys: [key] })
    const current = values[key]
    if (name) await this.client.call('config.set', { changes: { [key]: name }, revision })
    const skin = name || (typeof current === 'string' && current) || 'default'
    if (read === this.revision) {
      this.skin = skin
      if ((this.preview ?? this.mode) === 'skin') this.paint('skin')
    }
    return 'Skin · ' + skin + (this.mode === 'skin' ? '' : ' · Run /theme skin to apply it in Tern.')
  }

  async load(theme: Theme) {
    this.preview = null
    this.mode = theme
    if (theme === 'skin') await this.skinCommand('')
    else this.paint(theme)
  }

  async command(args: string) {
    if (!args || args === 'skin') await this.skinCommand('')
    if (!args) {
      this.preview = this.mode
      return
    }
    this.save(args)
  }

  private save(id: string) {
    const theme = THEMES.find(item => item.id === id)
    if (!theme) throw new Error('Use /theme tern, /theme nous or /theme skin.')
    savePreference(this.home, { theme: theme.id })
    this.preview = null
    this.mode = theme.id
    this.paint(this.mode)
  }

  select(id: string | undefined) {
    if (!this.preview) return
    this.preview = THEMES.find(item => item.id === id)?.id ?? null
    this.paint(this.preview ?? this.mode)
  }
}

/** Highlighting is a temporary paint. Only choosing a row writes a preference. */
import { IconDeviceDesktop, IconMoon, IconPalette, IconSun } from '@tabler/icons-react'
import { useLayoutEffect, useState } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { useColorMode } from '../panes/visibility'
import { appearancePrefs, profileSkin, resolveSkin, skinChanges, skinChoices } from '../profiles/appearance'
import { paintAppearance, paletteFor } from '../profiles/skins'
import type { PaletteGroup } from './table'

const modes = [
  ['system', IconDeviceDesktop],
  ['light', IconSun],
  ['dark', IconMoon],
] as const

export const useThemeRows = (themes: boolean) => {
  const services = useServices()
  const { t, backends, workspace, kv, look } = services
  const profile = useStore(workspace.tabs.active, tab => tab.profile)
  const owner = backends.connection === 'local' ? profile : 'default'
  const current = useStore(services.prefs)
  const saved = appearancePrefs(current, kv)
  const selected = profileSkin(saved, owner)
  const [mode, choose] = useColorMode()
  const [hover, highlight] = useState('')
  const committed = useStore(look)

  useLayoutEffect(() => {
    if (!hover) return
    const prefs = appearancePrefs(current, kv)
    const name = hover.startsWith('theme:') ? hover.slice(6) : selected
    const skin = resolveSkin(prefs, name)
    const brightness = hover.startsWith('mode:') ? hover.slice(5) : mode
    const dark =
      brightness === 'system' ? matchMedia('(prefers-color-scheme: dark)').matches : brightness === 'dark'
    const theme = dark ? 'dark' : 'light'
    const root = document.documentElement
    paintAppearance(root, skin ? paletteFor(skin, theme) : { theme })
    return () => paintAppearance(root, look.get())
  }, [hover, look, committed, selected, current, kv, mode])

  const pick = (name: string) => {
    const changes = skinChanges(saved, owner, name)
    const expected = Object.fromEntries(Object.keys(changes).map(key => [key, current[key] ?? null]))
    void services.writePrefs(changes, expected).catch((error: unknown) => {
      highlight('')
      services.toasts.show({ kind: 'error', message: error instanceof Error ? error.message : String(error) })
    })
  }

  const groups = (): PaletteGroup[] => {
    const list: PaletteGroup[] = [
      {
        id: 'mode',
        heading: t.t('settings.appearance.colorMode'),
        items: modes.map(([value, icon]) => ({
          id: 'mode:' + value,
          label: t.t(`settings.modeOptions.${value}.label`),
          keywords: [value, 'appearance', 'brightness', 'color mode'],
          current: value === mode,
          glyph: value === mode ? { kind: 'codicon', name: 'check' } : { kind: 'glyph', icon },
          keepOpen: true,
          run: () => choose(value),
        })),
      },
    ]
    if (themes) {
      list.unshift({
        id: 'marketplace',
        heading: '',
        items: [
          {
            id: 'theme-install',
            label: t.t('commandCenter.installTheme.title'),
            keywords: ['install', 'marketplace', 'vscode', 'vs code', 'download', 'new', 'color'],
            glyph: { kind: 'codicon', name: 'cloud-download' },
            to: 'marketplace',
          },
        ],
      })
      list.push({
        id: 'themes',
        heading: t.t('settings.appearance.themeTitle'),
        items: skinChoices(saved).map(({ name, label }) => ({
          id: 'theme:' + name,
          label,
          keywords: [name, 'theme', 'palette', 'appearance', 'skin'],
          current: name === selected,
          glyph:
            name === selected ? { kind: 'codicon', name: 'check' } : { kind: 'glyph', icon: IconPalette },
          keepOpen: true,
          run: () => pick(name),
        })),
      })
    }
    return list
  }
  return { groups, highlight }
}

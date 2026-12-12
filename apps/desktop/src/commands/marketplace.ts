import { useServices } from '../app/services'
import { useThemeGallery } from '../profiles/theme-gallery'
import type { PaletteRow, PaletteGroup } from './table'

export const useMarketplace = () => {
  const { t } = useServices()
  const { choices, installed, busy, status, failed, choose, selected, search } = useThemeGallery(true)
  const groups = (): PaletteGroup[] => {
    const rows: PaletteRow[] = choices.map(item => {
      const name = installed.get(item.id.toLowerCase())
      const action = busy === item.id ? 'installing' : name ? 'installed' : 'install'
      return {
        id: 'marketplace:' + item.id,
        label: item.label,
        keywords: [item.id],
        glyph: { kind: 'codicon', name: name ? 'check' : 'cloud-download' },
        current: selected === name,
        disabled: busy !== null,
        detail: item.id + ' · ' + t.t(`commandCenter.installTheme.${action}`),
        keepOpen: true,
        run: () => void choose(item.id),
      }
    })
    if (status)
      rows.unshift({
        id: 'theme-status',
        label: status,
        keywords: [],
        glyph: { kind: 'codicon', name: failed ? 'warning' : 'info' },
      })
    return [{ id: 'marketplace-results', heading: 'VS Code Marketplace', items: rows }]
  }
  return { groups, search }
}

/** Search starts on explicit entry. Only the chosen publisher's color data can become a preference. */
import type { MarketplaceEntry } from '@hermes/desktop-ipc'
import { useEffect, useRef, useState } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { appearancePrefs, importSkin, installedSkins, profileSkin, skinChanges } from '../profiles/appearance'
import type { PaletteGroup, PaletteRow } from './table'

interface Results {
  readonly query: string
  readonly items: readonly MarketplaceEntry[]
  readonly error?: string
}

export const useMarketplace = () => {
  const services = useServices()
  const { bridge, t, workspace, kv, backends } = services
  const profile = useStore(workspace.tabs.active, tab => tab.profile)
  const owner = backends.connection === 'local' ? profile : 'default'
  const current = useStore(services.prefs)
  const saved = appearancePrefs(current, kv)
  const installed = installedSkins(saved)
  const [query, search] = useState('')
  const [results, show] = useState<Results | null>(null)
  const [busy, select] = useState<string | null>(null)
  const [error, report] = useState('')
  const live = useRef(false)
  useEffect(() => {
    live.current = true
    return () => {
      live.current = false
    }
  }, [])
  useEffect(() => {
    let active = true
    const timer = setTimeout(() => {
      void bridge.invoke('appearance.searchThemes', { query }).then(
        items => active && show({ query, items }),
        () => active && show({ query, items: [], error: t.t('commandCenter.installTheme.error') }),
      )
    }, 250)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [query, bridge, t])

  const choose = async (id: string) => {
    if (busy) return
    select(id)
    report('')
    try {
      const existing = installed.get(id.toLowerCase())
      const changes = existing
        ? skinChanges(saved, owner, existing)
        : importSkin(saved, owner, await bridge.invoke('appearance.fetchTheme', { id }))
      if (!live.current || profile !== workspace.tabs.active.get().profile) return
      const expected = Object.fromEntries(Object.keys(changes).map(key => [key, current[key] ?? null]))
      await services.writePrefs(changes, expected)
    } catch (reason) {
      if (live.current) report(reason instanceof Error ? reason.message : String(reason))
    } finally {
      if (live.current) select(null)
    }
  }

  const groups = (): PaletteGroup[] => {
    const matches = results?.query === query ? results : null
    const choices = [...(matches?.items ?? [])]
    const id = query.trim()
    if (
      /^[\w-]+\.[\w-]+$/.test(id) &&
      id.length <= 256 &&
      !choices.some(item => item.id.toLowerCase() === id.toLowerCase())
    )
      choices.unshift({ id, label: id })
    const rows: PaletteRow[] = choices.map(item => {
      const name = installed.get(item.id.toLowerCase())
      const action = busy === item.id ? 'installing' : name ? 'installed' : 'install'
      return {
        id: 'marketplace:' + item.id,
        label: item.label,
        keywords: [item.id],
        glyph: { kind: 'codicon', name: name ? 'check' : 'cloud-download' },
        current: profileSkin(saved, owner) === name,
        disabled: busy !== null,
        detail: item.id + ' · ' + t.t(`commandCenter.installTheme.${action}`),
        keepOpen: true,
        run: () => void choose(item.id),
      }
    })
    const status =
      error ||
      matches?.error ||
      (!choices.length
        ? t.t(matches ? 'commandCenter.installTheme.empty' : 'commandCenter.installTheme.loading')
        : '')
    if (status)
      rows.unshift({
        id: 'theme-status',
        label: status,
        keywords: [],
        glyph: { kind: 'codicon', name: error || matches?.error ? 'warning' : 'info' },
      })
    return [{ id: 'marketplace-results', heading: 'VS Code Marketplace', items: rows }]
  }
  return {
    groups,
    search: (text: string) => {
      report('')
      search(text)
    },
  }
}

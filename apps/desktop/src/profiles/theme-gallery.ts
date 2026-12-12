/** Search starts on explicit entry. Only the chosen publisher's color data can become a preference. */
import type { MarketplaceEntry } from '@hermes/desktop-ipc'
import { useEffect, useRef, useState } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { appearancePrefs, importSkin, installedSkins, profileSkin, skinChanges } from './appearance'

interface Results {
  readonly query: string
  readonly items: readonly MarketplaceEntry[]
  readonly error?: string
}

export const useThemeGallery = (popular: boolean) => {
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
    if (!popular && !query.trim()) return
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
  }, [query, bridge, t, popular])

  const write = async (changes: Readonly<Record<string, string>>) => {
    if (!live.current || profile !== workspace.tabs.active.get().profile) return
    const expected = Object.fromEntries(Object.keys(changes).map(key => [key, current[key] ?? null]))
    await services.writePrefs(changes, expected)
  }
  const choose = async (id: string) => {
    if (busy) return
    select(id)
    report('')
    try {
      const existing = installed.get(id.toLowerCase())
      const changes = existing
        ? skinChanges(saved, owner, existing)
        : importSkin(saved, owner, await bridge.invoke('appearance.fetchTheme', { id }))
      await write(changes)
    } catch (reason) {
      if (live.current) report(reason instanceof Error ? reason.message : String(reason))
    } finally {
      if (live.current) select(null)
    }
  }

  const matches = results?.query === query ? results : null
  const choices = [...(matches?.items ?? [])]
  const id = query.trim()
  if (
    /^[\w-]+\.[\w-]+$/.test(id) &&
    id.length <= 256 &&
    !choices.some(item => item.id.toLowerCase() === id.toLowerCase())
  )
    choices.unshift({ id, label: id })
  const status =
    error ||
    matches?.error ||
    (!choices.length
      ? t.t(matches ? 'commandCenter.installTheme.empty' : 'commandCenter.installTheme.loading')
      : '')
  return {
    saved,
    owner,
    query,
    busy,
    write,
    choose,
    choices,
    installed,
    status,
    failed: !!error || !!matches?.error,
    selected: profileSkin(saved, owner),
    search: (text: string) => {
      report('')
      search(text)
    },
  }
}

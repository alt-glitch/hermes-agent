/** Local choices work offline. Petdex is only contacted after an explicit request. */
import type { PetEntry, PetGallery } from '@hermes/wire'
import { useEffect, useState } from 'react'
import { useServices } from '../app/services'
import { useConfigValue } from '../settings/fields'
import type { PaletteGroup, PaletteRow } from './table'

export const usePetRows = (profile: string) => {
  const { t, backends, settings } = useServices()
  const [online, browse] = useState(false)
  const [gallery, show] = useState<PetGallery | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, report] = useState('')
  const enabled = useConfigValue('display.pet.enabled', profile)
  const slug = useConfigValue('display.pet.slug', profile).value
  const on = enabled.value === true

  useEffect(() => {
    let live = true
    settings.open(profile)
    show(null)
    report('')
    void backends
      .client(profile)
      .then(client => client.call('pets.list', { online }))
      .then(
        result => live && show(result),
        reason => {
          if (live) report(online ? t.t('settings.appearance.pet.unreachable') : String(reason))
        },
      )
    return () => {
      live = false
    }
  }, [backends, online, profile, settings, t])

  const choose = async (pet: PetEntry) => {
    setBusy(true)
    report('')
    try {
      const updated = await (
        await backends.client(profile)
      ).call('pets.select', {
        slug: pet.slug,
        action: pet.installed ? 'select' : 'install',
      })
      show(updated)
      browse(false)
      await settings.config(profile).load(profile)
    } catch (reason) {
      report(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setBusy(false)
    }
  }

  return (): PaletteGroup[] => {
    const pets = gallery?.pets ?? []
    const selected = pets.find(p => p.installed && p.slug === slug) ?? pets.find(p => p.installed)
    const controls: PaletteRow[] = []
    if (!busy && (on || selected))
      controls.push({
        id: 'pet-toggle',
        label: t.t(on ? 'commandCenter.pets.turnOff' : 'commandCenter.pets.turnOn'),
        keywords: ['pet', 'toggle'],
        glyph: { kind: 'codicon', name: on ? 'eye-closed' : 'eye' },
        keepOpen: true,
        run: () => {
          if (on) enabled.set(false)
          else if (selected) void choose(selected)
        },
      })
    if (!busy)
      controls.push({
        id: 'pet-browse',
        label: online ? t.t('commandCenter.pets.installed') : 'Browse Petdex',
        keywords: ['gallery', 'online', 'local'],
        glyph: { kind: 'codicon', name: 'globe' },
        keepOpen: true,
        run: () => browse(!online),
      })
    controls.push(
      {
        id: 'appearance.generatePet',
        label: t.t('commandCenter.generatePet.title'),
        keywords: ['hatch'],
        glyph: { kind: 'codicon', name: 'add' },
      },
      {
        id: 'appearance.pets',
        label: t.t('settings.appearance.pet.title') + ' · ' + t.t('commandCenter.nav.settings.title'),
        keywords: ['settings', 'rename', 'remove'],
        glyph: { kind: 'codicon', name: 'settings-gear' },
      },
    )
    if (error || !gallery || !pets.length)
      controls.unshift({
        id: 'pet-status',
        label: error || t.t(gallery ? 'commandCenter.pets.noneAvailable' : 'commandCenter.pets.loading'),
        keywords: [],
        glyph: { kind: 'codicon', name: error ? 'warning' : 'info' },
      })
    return [
      { id: 'pet-options', heading: t.t('commandCenter.pets.title'), items: controls },
      {
        id: 'pet-list',
        heading: online ? 'Petdex' : t.t('commandCenter.pets.installed'),
        items: pets.map(pet => ({
          id: 'pet:' + pet.slug,
          label: pet.name,
          current: on && selected?.slug === pet.slug,
          keywords: [pet.slug, 'pet'],
          glyph: {
            kind: 'codicon',
            name: pet.installed ? (on && selected?.slug === pet.slug ? 'check' : 'heart') : 'cloud-download',
          },
          keepOpen: true,
          run: () => void choose(pet),
          disabled: busy,
        })),
      },
    ]
  }
}

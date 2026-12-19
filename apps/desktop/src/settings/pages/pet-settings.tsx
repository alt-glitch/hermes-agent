/** Installed pets work offline. The gallery contacts Petdex only after an explicit request. */
import { IconDownload, IconPaw, IconPencil, IconTrash } from '@tabler/icons-react'
import type { PetEntry, PetGallery, PetSelection } from '@hermes/wire'
import { useEffect, useMemo, useState, useRef } from 'react'

import { useServices } from '../../app/services'
import { ConfirmDialog } from '../../menus/dialogs'
import { PET_ROAM, PetSprite, petScale } from '../../windows/pet'
import { Button, Card, Note, Section } from '../blocks'
import { Toggle } from '../controls'
import { useConfigValue } from '../fields'
import { usePrefFlag } from '../machine'
import { SettingRow } from '../row'
import { AppliesTo, useOpenSettings, useScopedConfig } from '../scope'
import './pet-settings.css'

const CAP = 80

export const OpenPets = () => {
  const { t } = useServices()
  const openSettings = useOpenSettings()
  return (
    <SettingRow
      label={t.t('settings.appearance.pet.title')}
      description={t.t('settings.appearance.pet.intro')}
      control={
        <Button onClick={() => openSettings('config:appearance', 'pet')}>
          {t.t('settings.appearance.pet.chooseTitle')}
        </Button>
      }
    />
  )
}

const PetScale = ({ profile }: { readonly profile: string }) => {
  const { t } = useServices()
  const field = useConfigValue('display.pet.scale', profile)
  const scale = petScale(field.value)
  const [draft, preview] = useState<number | null>(null)
  const title = t.t('settings.appearance.pet.scaleTitle')
  const commit = () => {
    if (draft !== null && draft !== scale) field.set(draft)
    preview(null)
  }
  return (
    <SettingRow
      label={title}
      description={t.t('settings.appearance.pet.scaleDesc')}
      control={
        <div className="s-pet-controls">
          <input
            type="range"
            min={0.1}
            max={3}
            step={0.01}
            aria-label={title}
            value={draft ?? scale}
            onChange={event => preview(event.currentTarget.valueAsNumber)}
            onPointerUp={commit}
            onKeyUp={commit}
            onBlur={commit}
          />
          <output>{Math.round((draft ?? scale) * 100)}%</output>
        </div>
      }
    />
  )
}

/** A gallery can contain dozens of full-resolution atlases. Decode only those in view. */
const Thumbnail = ({ profile, slug }: { readonly profile: string; readonly slug: string }) => {
  const target = useRef<HTMLSpanElement>(null)
  const [visible, setVisible] = useState(false)
  useEffect(() => {
    const observer = new IntersectionObserver(([entry]) => setVisible(entry?.isIntersecting === true))
    if (target.current) observer.observe(target.current)
    return () => observer.disconnect()
  }, [])
  return (
    <span ref={target} className="s-pet-thumbnail">
      {visible && <PetSprite profile={profile} slug={slug} scale={0.35} mood="idle" />}
    </span>
  )
}

/** At most this many gallery thumbnails are asked at once: each can be a Petdex download, and a scroll must
 *  not fill the backend's read workers with them. */
const THUMBS_AT_ONCE = 3

/** A queue that runs at most `size` tasks at a time, in the order they were asked. */
const createQueue = (size: number) => {
  let running = 0
  const waiting: (() => void)[] = []
  const next = () => {
    if (running >= size) return
    const start = waiting.shift()
    if (start) {
      running += 1
      start()
    }
  }
  return <T,>(task: () => Promise<T>): Promise<T> =>
    new Promise<T>((resolve, reject) => {
      waiting.push(
        () =>
          void task()
            .then(resolve, reject)
            .finally(() => {
              running -= 1
              next()
            }),
      )
      next()
    })
}

type Queue = ReturnType<typeof createQueue>

/**
 * A Petdex pet not installed yet: its idle frame, cropped by the backend from the gallery sheet once the card
 * comes into view and handed back as a data URI (main's PetThumb over `pet.thumb`: the window's content policy
 * and Petdex's hotlink rules break a direct image of the sheet). A paw until then, or when there is none.
 */
const GalleryThumbnail = ({
  profile,
  pet,
  queue,
}: {
  readonly profile: string
  readonly pet: PetEntry
  readonly queue: Queue
}) => {
  const { backends } = useServices()
  const target = useRef<HTMLSpanElement>(null)
  const [src, setSrc] = useState('')
  useEffect(() => {
    const element = target.current
    if (!element || src) return
    let live = true
    const observer = new IntersectionObserver(
      entries => {
        if (!entries.some(entry => entry.isIntersecting)) return
        observer.disconnect()
        void queue(async () => {
          if (!live) return '' // scrolled away or closed before its turn: nothing is asked
          const client = await backends.client(profile)
          return (await client.call('pets.thumb', { slug: pet.slug, url: pet.sheet_url })).data_uri
        })
          .then(found => live && setSrc(found))
          .catch(() => undefined)
      },
      { rootMargin: '120px' },
    )
    observer.observe(element)
    return () => {
      live = false
      observer.disconnect()
    }
  }, [backends, profile, pet, src, queue])
  return (
    <span ref={target} className="s-pet-thumbnail" data-pet-thumb={src ? 'frame' : 'paw'}>
      {src ? <img alt="" aria-hidden src={src} className="s-pet-frame" /> : <IconPaw size={16} aria-hidden />}
    </span>
  )
}

const Gallery = ({ profile }: { readonly profile: string }) => {
  const { t, settings, backends } = useServices()
  const openSettings = useOpenSettings()
  const enabled = useConfigValue('display.pet.enabled', profile)
  const slug = useConfigValue('display.pet.slug', profile).value
  const [roam, setRoam] = usePrefFlag(PET_ROAM, false)
  const [gallery, setGallery] = useState<PetGallery | null>(null)
  const [online, setOnline] = useState(false)
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState('')
  const [search, setSearch] = useState('')
  const [rename, setRename] = useState<PetEntry | null>(null)
  const [remove, setRemove] = useState<PetEntry | null>(null)
  const [attempt, retry] = useState(0)
  const thumbs = useMemo(() => createQueue(THUMBS_AT_ONCE), [])

  useEffect(() => {
    let live = true
    setBusy(true)
    setError('')
    backends
      .client(profile)
      .then(client => client.call('pets.list', { online }))
      .then(
        result => live && setGallery(result),
        reason => {
          if (live) setError(online ? t.t('settings.appearance.pet.unreachable') : String(reason))
        },
      )
      .finally(() => {
        if (live) setBusy(false)
      })
    return () => {
      live = false
    }
  }, [profile, backends, online, attempt, t])

  const pets = gallery?.pets ?? []
  const current = pets.find(pet => pet.installed && pet.slug === slug) ?? pets.find(pet => pet.installed)
  const needle = search.trim().toLowerCase()
  const matches = pets.filter(pet => (pet.name + ' ' + pet.slug).toLowerCase().includes(needle))

  const change = async (params: PetSelection) => {
    const updated = await (await backends.client(profile)).call('pets.select', params)
    setGallery(updated)
    setOnline(false)
    setRename(null)
    await settings.config(profile).load(profile)
  }
  const run = async (task: () => Promise<void>) => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await task()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setBusy(false)
    }
  }
  const adopt = (pet: PetEntry) =>
    void run(() => change({ slug: pet.slug, action: pet.installed ? 'select' : 'install' }))
  const download = (pet: PetEntry) =>
    void run(async () => {
      const zip = await (await backends.client(profile)).call('pets.read', { slug: pet.slug, export: true })
      const link = document.createElement('a')
      link.href = 'data:application/zip;base64,' + zip.data
      link.download = zip.filename
      link.click()
    })
  const on = enabled.value === true
  const roamLabel = t.t('settings.appearance.pet.roamTitle')
  const title = t.t('settings.appearance.pet.chooseTitle')
  return (
    <Section
      region
      title={t.t('settings.appearance.pet.title')}
      aside={
        <Button onClick={() => openSettings('config:appearance', 'pet-studio')}>
          {t.t('commandCenter.generatePet.title')}
        </Button>
      }
      description={t.t('settings.appearance.pet.intro')}
    >
      <Card>
        <SettingRow
          setting="appearance.pet"
          label={title}
          description={t.t('settings.appearance.pet.chooseDesc')}
          control={
            <Toggle
              label={title}
              disabled={busy || (!on && !current)}
              checked={on}
              onChange={next => {
                if (!next) enabled.set(false)
                else if (current) adopt(current)
              }}
            />
          }
        />
        {on && (
          <>
            <PetScale profile={profile} />
            <SettingRow
              label={roamLabel}
              description={t.t('settings.appearance.pet.roamDesc')}
              control={<Toggle label={roamLabel} checked={roam} onChange={setRoam} />}
            />
          </>
        )}
      </Card>
      <div className="s-pet-controls">
        <input
          className="s-input"
          type="search"
          aria-label={t.t('settings.appearance.pet.searchPlaceholder')}
          placeholder={t.t('settings.appearance.pet.searchPlaceholder')}
          value={search}
          onChange={e => setSearch(e.currentTarget.value)}
        />
        <Button disabled={busy} onClick={() => setOnline(!online)}>
          {online ? t.t('commandCenter.pets.installed') : 'Browse Petdex'}
        </Button>
        {error && <Button onClick={() => retry(attempt + 1)}>{t.t('common.retry')}</Button>}
      </div>
      {error && <p role="alert">{error}</p>}
      {busy && <Note>{t.t('commandCenter.pets.loading')}</Note>}
      {!busy && (
        <Note>
          {matches.length > CAP
            ? t.t('settings.appearance.pet.countCapped', { cap: CAP, total: matches.length })
            : matches.length
              ? t.t('settings.appearance.pet.count', { n: matches.length })
              : needle
                ? t.t('settings.appearance.pet.noMatch', { query: search })
                : t.t('commandCenter.pets.noneAvailable')}
        </Note>
      )}
      <div className="s-pet-gallery">
        {matches.slice(0, CAP).map(pet => (
          <div className="s-pet-card" key={pet.slug}>
            <button
              className="s-pet-choice"
              type="button"
              disabled={busy}
              aria-pressed={on && pet.slug === current?.slug}
              onClick={() => adopt(pet)}
            >
              {pet.installed ? (
                <Thumbnail profile={profile} slug={pet.slug} />
              ) : (
                <GalleryThumbnail profile={profile} pet={pet} queue={thumbs} />
              )}
              <span>{pet.name}</span>
              <small>{pet.installed ? t.t('settings.appearance.pet.installedTag') : pet.slug}</small>
            </button>
            {pet.installed &&
              (rename?.slug === pet.slug ? (
                <form
                  onSubmit={event => {
                    event.preventDefault()
                    void run(() => change({ action: 'rename', slug: pet.slug, name: rename.name.trim() }))
                  }}
                >
                  <input
                    className="s-input"
                    aria-label={t.t('settings.appearance.pet.renameTitle')}
                    autoFocus
                    maxLength={80}
                    value={rename.name}
                    onChange={event => setRename({ ...pet, name: event.currentTarget.value })}
                    onKeyDown={event => {
                      if (event.key === 'Escape') setRename(null)
                    }}
                  />
                  <Button size="sm" disabled={busy} onClick={() => setRename(null)}>
                    {t.t('common.cancel')}
                  </Button>
                  <button
                    type="submit"
                    className="s-button"
                    data-size="sm"
                    disabled={busy || !rename.name.trim()}
                  >
                    {t.t('settings.appearance.pet.renameSave')}
                  </button>
                </form>
              ) : (
                <div className="s-pet-controls">
                  <Button
                    size="sm"
                    tone="ghost"
                    disabled={busy}
                    label={t.t('settings.appearance.pet.rename', { name: pet.name })}
                    onClick={() => setRename(pet)}
                  >
                    <IconPencil size={14} />
                  </Button>
                  <Button
                    size="sm"
                    tone="ghost"
                    disabled={busy}
                    label={t.t('settings.appearance.pet.exportPet', { name: pet.name })}
                    onClick={() => download(pet)}
                  >
                    <IconDownload size={14} />
                  </Button>
                  <Button
                    size="sm"
                    tone="ghost"
                    disabled={busy}
                    label={t.t('settings.appearance.pet.uninstall', { name: pet.name })}
                    onClick={() => setRemove(pet)}
                  >
                    <IconTrash size={14} />
                  </Button>
                </div>
              ))}
          </div>
        ))}
      </div>
      {remove && (
        <ConfirmDialog
          open
          onOpenChange={open => {
            if (!open) setRemove(null)
          }}
          title={t.t('settings.appearance.pet.deleteTitle', { name: remove.name })}
          description={t.t('settings.appearance.pet.deleteBody')}
          confirmLabel={t.t('settings.appearance.pet.deleteConfirm')}
          busyLabel={t.t('settings.appearance.pet.deleteConfirm')}
          failedLabel={t.t('settings.appearance.pet.uninstallFailed', { slug: remove.slug })}
          onConfirm={() => change({ slug: remove.slug, action: 'remove' })}
        />
      )}
    </Section>
  )
}

export const PetSettings = () => {
  const profile = useScopedConfig()
  return (
    <div className="s-stack">
      <AppliesTo />
      <Gallery profile={profile} key={profile} />
    </div>
  )
}

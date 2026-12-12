import type { Profile } from '@hermes/wire'
import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { useServices } from '../app/services'
import { Orb, useAvatar } from '../ui/agent-orb'
import { Codicon } from '../ui/icon'
import { MASKS } from './avatar'
import './avatar-picker.css'

const cells = Array.from({ length: 256 }, (_, index) => index)
type Choice = { color: string } | { shape: string } | { avatar: string }

// Apply the original square crop here. Neither the source file nor its
// embedded metadata needs to be sent to a remote machine.
async function squarePhoto(file: File) {
  const bitmap = await createImageBitmap(file)
  try {
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 256
    const context = canvas.getContext('2d')
    if (!context) throw new Error('Canvas unavailable')
    const { width, height } = bitmap
    const side = Math.min(width, height)
    context.drawImage(bitmap, (width - side) / 2, (height - side) / 2, side, side, 0, 0, 256, 256)
    return canvas.toDataURL('image/png')
  } finally {
    bitmap.close()
  }
}

// One tab stop for the grid. Arrow navigation adapts to the number of
// columns that fit at this window size and zoom level.
const navigate = (event: KeyboardEvent<HTMLDivElement>) => {
  if (!(event.target instanceof HTMLButtonElement)) return
  const buttons = Array.from(event.currentTarget.querySelectorAll('button'))
  const index = buttons.indexOf(event.target)
  const columns = buttons.findIndex(button => button.offsetTop !== buttons[0]?.offsetTop)
  const target: Record<string, number> = {
    ArrowLeft: index - 1,
    ArrowRight: index + 1,
    ArrowUp: index - columns,
    ArrowDown: index + columns,
    Home: 0,
    End: buttons.length - 1,
  }
  const next = target[event.key]
  if (next === undefined) return
  event.preventDefault()
  buttons[next]?.focus()
}

export const AvatarPicker = ({ profile }: { readonly profile: Profile }) => {
  const { backends, profiles, t } = useServices()
  const current = useAvatar(profile.name)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState<Choice | null>(null)
  const [fileError, setFileError] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const grid = useRef<HTMLDivElement>(null)
  useEffect(() => {
    grid.current?.querySelector('[aria-pressed=true]')?.scrollIntoView({ block: 'nearest' })
  }, [open, current.cell])

  const choose = async (inputChoice: Choice | File | undefined) => {
    if (busy || !inputChoice) return
    setBusy(true)
    setRetry(null)
    setFileError(null)
    let choice: Choice | null = null
    try {
      if (inputChoice instanceof File) {
        if (inputChoice.size > 15_000_000) {
          setFileError(t.t('plugins.hermesBots.avatar.imageTooLarge'))
          return
        }
        if (!/^image\/(png|jpeg|webp|gif)$/.test(inputChoice.type)) throw new Error('Unsupported image')
        choice = { avatar: await squarePhoto(inputChoice) }
      } else choice = inputChoice
      const client = await backends.client()
      const photo = 'avatar' in choice || 'shape' in choice
      await client.call('profiles.update', {
        name: profile.name,
        revision: profile.revision,
        ...(photo && { avatar_revision: profile.avatar_revision, avatar: '' }),
        ...choice,
      })
    } catch {
      if (choice) setRetry(choice)
      else setFileError(t.t('features.agentOverview.sheetCouldNotSave'))
    } finally {
      if (choice) await profiles.load(backends.home())
      setBusy(false)
    }
  }

  const shape = (cell: number, inverted = current.inverted) =>
    void choose({ shape: 'orb:' + cell + (inverted ? ':inv' : '') })
  return (
    <fieldset className="avatar-picker" disabled={busy} aria-label={t.t('features.agentOverview.nameColor')}>
      <div className="avatar-controls">
        <Orb {...current} className="avatar-preview" />
        <div className="avatar-colors" role="group" aria-label={t.t('features.firstTime.splash.theme.color')}>
          {MASKS.map(mask => (
            <button
              key={mask.id}
              type="button"
              aria-label={t.t(`features.firstTime.splash.theme.colors.${mask.id}`)}
              aria-pressed={mask.id === current.mask}
              style={{ backgroundColor: `var(--portal-orb-mask-${mask.id})` }}
              onClick={() => mask.id !== current.mask && void choose({ color: mask.hex })}
            />
          ))}
        </div>
      </div>
      <div className="avatar-controls">
        <input
          ref={input}
          type="file"
          hidden
          accept="image/png,image/jpeg,image/webp,image/gif"
          onChange={event => {
            void choose(event.currentTarget.files?.[0])
            event.currentTarget.value = ''
          }}
        />
        <button type="button" className="app-dialog-button" onClick={() => input.current?.click()}>
          <Codicon name="cloud-upload" />
          {t.t('plugins.hermesBots.avatar.upload')}
        </button>
        {profile.avatar_revision && (
          <button type="button" className="app-dialog-button" onClick={() => void choose({ avatar: '' })}>
            {t.t('plugins.hermesBots.avatar.removeImage')}
          </button>
        )}
      </div>
      {fileError && (
        <div className="app-dialog-error" role="alert">
          {fileError}
        </div>
      )}
      <div className="avatar-controls">
        <button
          type="button"
          className="app-dialog-button"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {t.t('features.agentOverview.chooseArtwork')}
          <Codicon name={open ? 'chevron-up' : 'chevron-down'} />
        </button>
        <button
          type="button"
          className="app-dialog-button"
          aria-pressed={current.inverted}
          onClick={() => shape(current.cell, !current.inverted)}
        >
          {t.t('features.agentOverview.invertColors')}
        </button>
        <button
          type="button"
          className="app-dialog-button"
          aria-label={t.t('plugins.hermesBots.avatar.randomize')}
          onClick={() => shape((current.cell + 1 + Math.floor(Math.random() * 255)) % 256)}
        >
          <Codicon name="sparkle" />
        </button>
      </div>
      {open && (
        <div
          ref={grid}
          className="avatar-grid"
          role="group"
          onKeyDown={navigate}
          aria-label={t.t('features.agentOverview.chooseArtwork')}
        >
          {cells.map(index => (
            <button
              key={index}
              type="button"
              tabIndex={index === current.cell ? 0 : -1}
              aria-pressed={index === current.cell}
              aria-label={t.t('features.agentOverview.avatarNumber', { number: index + 1 })}
              onClick={() => shape(index)}
            >
              <Orb {...current} cell={index} photo={null} />
            </button>
          ))}
        </div>
      )}
      {retry && (
        <div role="alert" className="app-dialog-error">
          {t.t('features.agentOverview.sheetCouldNotSave')}
          <button className="app-dialog-button" type="button" onClick={() => void choose(retry)}>
            {t.t('common.retry')}
          </button>
        </div>
      )}
    </fieldset>
  )
}

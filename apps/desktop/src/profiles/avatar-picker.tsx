import type { Profile } from '@hermes/wire'
import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { useServices } from '../app/services'
import { Orb, useAvatar } from '../ui/agent-orb'
import { Codicon } from '../ui/icon'
import { MASKS } from './avatar'
import './avatar-picker.css'

const cells = Array.from({ length: 256 }, (_, index) => index)
type Choice = { color: string } | { shape: string }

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
  const grid = useRef<HTMLDivElement>(null)
  useEffect(() => {
    grid.current?.querySelector('[aria-pressed=true]')?.scrollIntoView({ block: 'nearest' })
  }, [open, current.cell])

  const choose = async (choice: Choice) => {
    if (busy) return
    setBusy(true)
    setRetry(null)
    try {
      const client = await backends.client()
      await client.call('profiles.update', { name: profile.name, revision: profile.revision, ...choice })
    } catch {
      setRetry(choice)
    } finally {
      await profiles.load(backends.home())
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
              <Orb {...current} cell={index} />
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

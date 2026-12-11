/**
 * Create and rename a profile. Each dialog stays open while its write runs and closes only when the
 * server took it; a refusal keeps what the user typed and shows the server's words.
 *
 * Waiting on the wire: cloning (`profiles.create{clone_from}` answers `unsupported`, cli lead) and an
 * initial SOUL.md (no field on `profiles.create`, rpc) are drawn disabled; naming the default
 * profile (a display name, main's rename of `default`) has no verb (rpc).
 */

import { useEffect, useState, type FormEvent } from 'react'

import { useServices } from '../app/services'
import { DialogFrame } from '../menus/dialogs'
import { isValidProfileName } from './label'
import './profiles.css'

/** A name as main's field takes it: lowercase, spaces become hyphens, nothing else kept. */
const slug = (value: string): string =>
  value
    .toLowerCase()
    .replaceAll(/\s+/g, '-')
    .replaceAll(/[^a-z0-9_-]/g, '')

const message = (error: unknown, fallback: string): string =>
  error instanceof Error && error.message.trim() !== '' ? error.message : fallback

export const CreateProfileDialog = ({
  open,
  onOpenChange,
  onCreate,
}: {
  readonly open: boolean
  readonly onOpenChange: (open: boolean) => void
  /** Creates the profile; resolves when the server has it. */
  readonly onCreate: (name: string) => Promise<void>
}) => {
  const { t, look } = useServices()
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (!open) return
    setName('')
    setError(null)
  }, [open])
  const trimmed = name.trim()
  const invalid = trimmed !== '' && !isValidProfileName(trimmed)
  const submit = async (event: FormEvent): Promise<void> => {
    event.preventDefault()
    if (busy) return
    if (trimmed === '' || invalid) {
      setError(
        invalid
          ? t.t('profiles.invalidName', { hint: t.t('profiles.nameHint') })
          : t.t('profiles.nameRequired'),
      )
      return
    }
    setBusy(true)
    setError(null)
    try {
      await onCreate(trimmed)
      onOpenChange(false)
    } catch (failure) {
      setError(message(failure, t.t('profiles.failedCreate')))
    } finally {
      setBusy(false)
    }
  }
  return (
    <DialogFrame
      description={t.t('profiles.createDesc')}
      onOpenChange={next => !busy && onOpenChange(next)}
      open={open}
      title={t.t('profiles.newProfile')}
    >
      <form className="profile-form" onSubmit={event => void submit(event)}>
        <label className="profile-field">
          <span className="profile-field-label">{t.t('profiles.nameLabel')}</span>
          <input
            aria-invalid={invalid}
            autoFocus
            className="app-dialog-input"
            disabled={busy}
            onChange={event => setName(slug(event.currentTarget.value))}
            placeholder={look.get().shell === 'portal' ? 'my-agent' : 'my-profile'}
            value={name}
          />
          <span className="profile-field-hint" data-error={invalid}>
            {t.t('profiles.nameHint')}
          </span>
        </label>
        <label className="profile-field">
          <span className="profile-field-label">{t.t('profiles.cloneFrom')}</span>
          <select className="app-dialog-input" disabled value="">
            <option value="">{t.t('profiles.cloneFromNone')}</option>
          </select>
          <span className="profile-field-hint">{t.t('profiles.cloneFromDesc')}</span>
        </label>
        <label className="profile-field">
          <span className="profile-field-label">
            SOUL.md <span className="profile-field-optional">{t.t('profiles.soulOptional')}</span>
          </span>
          <textarea
            className="app-dialog-input profile-soul-input"
            disabled
            placeholder={t.t('profiles.soulPlaceholder', { mode: t.t('profiles.soulPlaceholderEmpty') })}
          />
        </label>
        {error !== null && (
          <p className="app-dialog-error" role="alert">
            {error}
          </p>
        )}
        <div className="app-dialog-footer">
          <button
            className="app-dialog-button"
            disabled={busy}
            onClick={() => onOpenChange(false)}
            type="button"
          >
            {t.t('common.cancel')}
          </button>
          <button
            className="app-dialog-button"
            data-variant="primary"
            disabled={busy || trimmed === '' || invalid}
            type="submit"
          >
            {busy ? t.t('profiles.creating') : t.t('profiles.createAction')}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
}

export const RenameProfileDialog = ({
  current,
  onOpenChange,
  onRename,
}: {
  /** The profile being renamed; null: closed. */
  readonly current: string | null
  readonly onOpenChange: (open: boolean) => void
  readonly onRename: (from: string, to: string) => Promise<void>
}) => {
  const { t } = useServices()
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (current === null) return
    setName(current)
    setError(null)
  }, [current])
  const trimmed = name.trim()
  const unchanged = trimmed === current
  const invalid = trimmed !== '' && !unchanged && !isValidProfileName(trimmed)
  const submit = async (event: FormEvent): Promise<void> => {
    event.preventDefault()
    if (busy || current === null || unchanged || invalid || trimmed === '') return
    setBusy(true)
    setError(null)
    try {
      await onRename(current, trimmed)
      onOpenChange(false)
    } catch (failure) {
      setError(message(failure, t.t('profiles.failedRename')))
    } finally {
      setBusy(false)
    }
  }
  return (
    <DialogFrame
      description={`${t.t('profiles.renameDescPrefix')}~/.local/bin${t.t('profiles.renameDescSuffix')}`}
      onOpenChange={next => !busy && onOpenChange(next)}
      open={current !== null}
      title={t.t('profiles.renameTitle')}
    >
      <form className="profile-form" onSubmit={event => void submit(event)}>
        <label className="profile-field">
          <span className="profile-field-label">{t.t('profiles.newNameLabel')}</span>
          <input
            aria-invalid={invalid}
            autoFocus
            className="app-dialog-input"
            disabled={busy}
            onChange={event => setName(slug(event.currentTarget.value))}
            value={name}
          />
          <span className="profile-field-hint" data-error={invalid}>
            {t.t('profiles.nameHint')}
          </span>
        </label>
        {error !== null && (
          <p className="app-dialog-error" role="alert">
            {error}
          </p>
        )}
        <div className="app-dialog-footer">
          <button
            className="app-dialog-button"
            disabled={busy}
            onClick={() => onOpenChange(false)}
            type="button"
          >
            {t.t('common.cancel')}
          </button>
          <button
            className="app-dialog-button"
            data-variant="primary"
            disabled={busy || invalid || unchanged || trimmed === ''}
            type="submit"
          >
            {busy ? t.t('profiles.renaming') : t.t('profiles.rename')}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
}

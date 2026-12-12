/**
 * Create and rename a profile. Each dialog stays open while its write runs and closes only when the
 * server took it; a refusal keeps what the user typed and shows the server's words.
 */

import type { CreateProfile, Profile } from '@hermes/wire'
import { useEffect, useId, useState, type FormEvent } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { NONE } from '../core/store'
import { DialogFrame } from '../menus/dialogs'
import { isValidProfileName, profileLabel } from './label'
import './profiles.css'

/** A name as main's field takes it: lowercase, spaces become hyphens, nothing else kept. */
const slug = (value: string): string =>
  value
    .toLowerCase()
    .replaceAll(/\s+/g, '-')
    .replaceAll(/[^a-z0-9_-]/g, '')

const message = (error: unknown, fallback: string): string =>
  error instanceof Error && error.message.trim() !== '' ? error.message : fallback

const IdentityFields = ({ profile, busy }: { readonly profile?: Profile; readonly busy: boolean }) => {
  const { t } = useServices()
  return (
    <>
      <label className="profile-field">
        <span className="profile-field-label">{t.t('profiles.displayNameLabel')}</span>
        <input
          className="app-dialog-input"
          defaultValue={profile?.display_name ?? ''}
          disabled={busy}
          name="display_name"
        />
      </label>
      <label className="profile-field">
        <span className="profile-field-label">{t.t('settings.personalities.description')}</span>
        <input
          className="app-dialog-input"
          defaultValue={profile?.description ?? ''}
          disabled={busy}
          name="description"
        />
      </label>
    </>
  )
}

const identity = (form: HTMLFormElement) => {
  const data = new FormData(form)
  return {
    display_name: String(data.get('display_name') ?? '').trim(),
    description: String(data.get('description') ?? '').trim(),
  }
}

/** Editing the display name leaves the directory, history and other settings intact. */
export const ProfileIdentity = ({ profile }: { readonly profile: Profile }) => {
  const { backends, profiles, t, toasts } = useServices()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const save = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (busy) return
    const fields = identity(event.currentTarget)
    setBusy(true)
    setError(null)
    try {
      const client = await backends.client()
      const saved = await client.call('profiles.update', {
        name: profile.name,
        ...(fields.display_name === (profile.display_name ?? '')
          ? {}
          : { display_name: fields.display_name }),
        ...(fields.description === (profile.description ?? '') ? {} : { description: fields.description }),
      })
      await profiles.load(backends.home())
      toasts.show({ kind: 'success', title: t.t('messaging.saved'), message: profileLabel(saved) })
    } catch (failure) {
      setError(message(failure, t.t('profiles.failedRename')))
    } finally {
      setBusy(false)
    }
  }
  return (
    <form className="profile-identity-form" onSubmit={event => void save(event)}>
      <IdentityFields profile={profile} busy={busy} />
      {error !== null && (
        <p className="app-dialog-error" role="alert">
          {error}
        </p>
      )}
      <div className="app-dialog-footer">
        <button className="app-dialog-button" disabled={busy} type="submit">
          {t.t('common.save')}
        </button>
      </div>
    </form>
  )
}

export const CreateProfileDialog = ({
  open,
  onOpenChange,
  onCreate,
  initialCloneFrom,
  remoteTarget,
}: {
  readonly initialCloneFrom?: string | undefined
  readonly remoteTarget?: string | undefined
  readonly open: boolean
  readonly onOpenChange: (open: boolean) => void
  /** Creates the profile; resolves when the server has it. */
  readonly onCreate: (params: CreateProfile) => Promise<void>
}) => {
  const { t, profiles } = useServices()
  const options = useStore(profiles.state, state => state.value?.profiles ?? NONE)
  const sharingHint = useId()
  const [shareAuth, setShareAuth] = useState(true)
  const [noSkills, setNoSkills] = useState(false)
  const [cloneFrom, setCloneFrom] = useState(initialCloneFrom ?? '')
  const [soul, setSoul] = useState('')
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  useEffect(() => {
    if (!open) return
    setName('')
    setShareAuth(true)
    setNoSkills(false)
    setCloneFrom(initialCloneFrom ?? '')
    setSoul('')
    setError(null)
  }, [open, initialCloneFrom])
  const trimmed = name.trim()
  const invalid = trimmed !== '' && !isValidProfileName(trimmed)
  const submit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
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
      await onCreate({
        name: trimmed,
        share_auth: shareAuth,
        ...identity(event.currentTarget),
        ...(cloneFrom ? { clone_from: cloneFrom } : { no_skills: noSkills }),
        ...(soul.trim() ? { soul } : {}),
      })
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
            name="name"
            autoFocus
            className="app-dialog-input"
            disabled={busy}
            onChange={event => setName(slug(event.currentTarget.value))}
            placeholder={t.shell === 'portal' ? 'my-agent' : 'my-profile'}
            value={name}
          />
          <span className="profile-field-hint" data-error={invalid}>
            {t.t('profiles.nameHint')}
          </span>
        </label>
        <div className="profile-create-identity">
          <IdentityFields busy={busy} />
        </div>
        <label className="profile-field">
          <span className="profile-field-label">{t.t('profiles.cloneFrom')}</span>
          <select
            className="app-dialog-input"
            name="clone_from"
            disabled={busy}
            value={cloneFrom}
            onChange={event => setCloneFrom(event.currentTarget.value)}
          >
            <option value="">{t.t('plugins.hermesBots.editor.freshProfile')}</option>
            {options.map(profile => (
              <option key={profile.name} value={profile.name}>
                {profileLabel(profile)}
              </option>
            ))}
          </select>
          {cloneFrom !== '' && <span className="profile-field-hint">{t.t('profiles.cloneFromDesc')}</span>}
        </label>
        {cloneFrom === '' && (
          <label className="profile-field-label profile-checkbox">
            <input
              type="checkbox"
              name="no_skills"
              checked={noSkills}
              disabled={busy}
              onChange={event => setNoSkills(event.currentTarget.checked)}
            />
            {t.t('plugins.hermesBots.editor.createEmpty')}
          </label>
        )}
        <div className="profile-field">
          <label className="profile-field-label profile-checkbox">
            <input
              type="checkbox"
              name="share_auth"
              checked={shareAuth}
              disabled={busy}
              aria-describedby={sharingHint}
              onChange={event => setShareAuth(event.currentTarget.checked)}
            />
            {remoteTarget === undefined
              ? t.t('plugins.hermesBots.editor.shareKeys')
              : t.t('plugins.hermesBots.editor.shareKeysOn', { target: remoteTarget })}
          </label>
          <span className="profile-field-hint" id={sharingHint}>
            {t.t('plugins.hermesBots.editor.shareKeysHint')}
          </span>
        </div>
        <label className="profile-field">
          <span className="profile-field-label">
            SOUL.md <span className="profile-field-optional">{t.t('profiles.soulOptional')}</span>
          </span>
          <textarea
            className="app-dialog-input profile-soul-input"
            name="soul"
            disabled={busy}
            value={soul}
            onChange={event => setSoul(event.currentTarget.value)}
            placeholder={t.t('profiles.soulPlaceholder', {
              mode: t.t(cloneFrom ? 'profiles.soulPlaceholderCloned' : 'profiles.soulPlaceholderEmpty'),
            })}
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
  importReason,
  onOpenChange,
  onRename,
}: {
  readonly importReason?: string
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
      description={
        importReason ?? `${t.t('profiles.renameDescPrefix')}~/.local/bin${t.t('profiles.renameDescSuffix')}`
      }
      onOpenChange={next => !busy && onOpenChange(next)}
      open={current !== null}
      title={t.t(importReason ? 'profiles.importProfile' : 'profiles.renameTitle')}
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
            {busy ? t.t('profiles.saving') : t.t(importReason ? 'profiles.importProfile' : 'profiles.rename')}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
}

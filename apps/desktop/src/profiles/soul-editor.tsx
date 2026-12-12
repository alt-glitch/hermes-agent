/** Edits apply to future system prompts. A failed or stale write leaves the draft intact. */
import type { ProfileSoul } from '@hermes/wire'
import { useState } from 'react'

import { useServices } from '../app/services'
import { usePageRead } from '../overlay/read'
import { PanelSectionLabel } from '../overlay/panel'

export const SoulEditor = ({ name }: { readonly name: string }) => {
  const { backends, t } = useServices()
  const { state, reload } = usePageRead(async () =>
    (await backends.client()).call('profiles.get_soul', { name }),
  )
  return (
    <section className="profile-soul">
      <div className="profile-soul-head">
        <PanelSectionLabel>SOUL.md</PanelSectionLabel>
        <p>{t.t('profiles.soulDesc')}</p>
      </div>
      {state.status === 'failed' ? (
        <button type="button" className="panel-action" onClick={() => void reload()}>
          {t.t('profiles.failedLoadSoul')} · {t.t('common.retry')}
        </button>
      ) : state.value === null ? (
        <p>{t.t('profiles.loadingSoul')}</p>
      ) : (
        <SoulDocument name={name} original={state.value} />
      )}
    </section>
  )
}

const SoulDocument = ({ name, original }: { readonly name: string; readonly original: ProfileSoul }) => {
  const { backends, t, toasts } = useServices()
  const [saved, setSaved] = useState(original)
  const [content, setContent] = useState(original.content)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const dirty = saved.content !== content
  const save = async () => {
    if (busy || !dirty) return
    setBusy(true)
    setError(null)
    try {
      const client = await backends.client()
      const result = await client.call('profiles.set_soul', { name, content, revision: saved.revision })
      setSaved(result)
      toasts.show({ kind: 'success', title: t.t('profiles.soulSaved'), message: name })
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t.t('profiles.failedSaveSoul'))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      {!saved.exists && <p className="profile-field-hint">{t.t('profiles.soulMissing')}</p>}
      <div className="profile-soul-editor">
        <textarea
          aria-label="SOUL.md"
          className="profile-soul-text"
          spellCheck={false}
          placeholder={t.t('profiles.emptySoul')}
          value={content}
          onChange={event => setContent(event.currentTarget.value)}
        />
      </div>
      {error !== null && (
        <p className="app-dialog-error" role="alert">
          {error}
        </p>
      )}
      <div className="profile-soul-actions">
        {dirty && <span className="profile-field-hint">{t.t('profiles.unsavedChanges')}</span>}
        <button
          className="panel-action"
          data-primary
          disabled={busy || !dirty}
          onClick={() => void save()}
          type="button"
        >
          <svg aria-hidden fill="none" height="14" viewBox="0 0 24 24" width="14">
            <path
              d="M5 3h11l3 3v13a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V3z M8 3v5h7V3 M8 21v-7h8v7"
              stroke="currentColor"
              strokeWidth="2"
            />
          </svg>
          {t.t(busy ? 'profiles.saving' : 'profiles.saveSoul')}
        </button>
      </div>
    </>
  )
}

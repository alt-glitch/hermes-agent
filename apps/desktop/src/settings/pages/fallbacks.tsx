/** Fallback models for this agent. Persist complete edits against the revision shown. */

import type { ModelCatalog } from '@hermes/wire'
import { IconArrowDown, IconArrowUp, IconPlus, IconX } from '@tabler/icons-react'
import { useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { Choice, type ChoiceOption } from '../controls'
import { fallbackCount, fallbackEdits, fallbackRows, type FallbackRow } from '../fallbacks'
import { useConfigValue } from '../fields'
import { useScopeCatalog } from './model-catalog'
import { useRouteSave } from './model-routes'

const KEY = 'fallback_providers'

export const useFallbackCount = (): number => fallbackCount(useConfigValue(KEY).value)

/** A hand-written provider or model may be absent from the current catalog. */
const including = (options: readonly ChoiceOption[], value: string) =>
  value && !options.some(option => option.value === value) ? [{ value, label: value }, ...options] : options

const modelsOf = (catalog: ModelCatalog | null, provider: string) =>
  (catalog?.providers.find(entry => entry.id === provider)?.models ?? []).map(model => ({
    value: model.id,
    label: model.name,
  }))

export const FallbackEditor = ({ variant }: { readonly variant: 'card' | 'inline' }) => {
  const { t, settings } = useServices()
  const profile = useStore(settings.scope)
  const config = useStore(settings.config(profile).state, state => state.value)
  const [catalog] = useScopeCatalog()
  const { commit, busy, failed } = useRouteSave()
  const next = useRef(0)
  const [draft, setDraft] = useState<{ revision: string; rows: readonly FallbackRow[] } | null>(null)
  const stored = fallbackRows(config?.values[KEY])
  const rows = draft?.revision === config?.revision && draft ? draft.rows : stored
  const change = async (changed: readonly FallbackRow[]) => {
    if (busy || !config) return
    setDraft({ revision: config.revision, rows: changed })
    const plan = fallbackEdits(stored, changed)
    if (!plan.changed) return
    let savedRevision = ''
    const done = await commit(async (client, revision) => {
      const saved = await client.call('models.fallbacks', { revision, entries: plan.entries })
      savedRevision = saved.revision
    })
    setDraft(done ? { revision: savedRevision, rows: plan.saved } : null)
  }
  const update = (index: number, patch: { model: string; provider?: string }) =>
    void change(rows.map((row, at) => (at === index ? { ...row, ...patch } : row)))
  const move = (index: number, delta: -1 | 1): void => {
    const target = index + delta
    if (target < 0 || target >= rows.length) return
    const changed = [...rows]
    const [moved] = changed.splice(index, 1)
    if (moved !== undefined) changed.splice(target, 0, moved)
    void change(changed)
  }
  const add = () => void change([...rows, { id: --next.current, original: null, provider: '', model: '' }])
  const providers = (catalog?.providers ?? []).map(entry => ({ value: entry.id, label: entry.name }))

  const list = rows.map((row, index) => (
    <div className="s-fallback-row" key={row.id}>
      <span className="s-fallback-steps">
        <button
          aria-label={`Move fallback ${index + 1} up`}
          className="s-icon"
          disabled={busy || index === 0}
          onClick={() => move(index, -1)}
          type="button"
        >
          <IconArrowUp size={12} />
        </button>
        <button
          aria-label={`Move fallback ${index + 1} down`}
          className="s-icon"
          disabled={busy || index === rows.length - 1}
          onClick={() => move(index, 1)}
          type="button"
        >
          <IconArrowDown size={12} />
        </button>
      </span>
      <Choice
        disabled={busy}
        label={`Fallback ${index + 1} ${t.t('settings.model.provider')}`}
        onChange={provider => update(index, { provider, model: '' })}
        options={including(providers, row.provider)}
        placeholder={t.t('settings.model.provider')}
        value={row.provider}
      />
      <Choice
        disabled={busy}
        label={`Fallback ${index + 1} ${t.t('settings.model.model')}`}
        onChange={model => update(index, { model })}
        key={row.provider}
        options={including(modelsOf(catalog, row.provider), row.model)}
        placeholder={t.t('settings.model.model')}
        value={row.model}
      />
      <button
        aria-label={t.t('common.remove')}
        className="s-icon"
        disabled={busy}
        onClick={() => void change(rows.filter((_, at) => at !== index))}
        type="button"
      >
        <IconX size={14} />
      </button>
    </div>
  ))

  if (variant === 'card')
    return (
      <>
        {rows.length === 0 && <div className="s-empty">{t.t('settings.model.fallbackEmpty')}</div>}
        {failed && (
          <p className="s-note" role="alert">
            {failed}
          </p>
        )}
        {list}
        <button className="s-add-row" disabled={busy} onClick={add} type="button">
          <IconPlus aria-hidden size={16} />
          <span>{t.t('settings.model.fallbackAdd')}</span>
        </button>
      </>
    )
  return (
    <div className="s-fallback-list">
      {rows.length === 0 && <p className="s-note">{t.t('settings.model.fallbackEmpty')}</p>}
      {failed && (
        <p className="s-note" role="alert">
          {failed}
        </p>
      )}
      {list}
      <div>
        <button className="s-add-link" disabled={busy} onClick={add} type="button">
          <IconPlus size={14} />
          <span>{t.t('settings.model.fallbackAdd')}</span>
        </button>
      </div>
    </div>
  )
}

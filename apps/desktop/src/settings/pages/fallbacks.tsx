/**
 * The fallback chain (`fallback_providers`): provider and model pairs tried in order when the main
 * model fails. A row being filled in stays on screen only; the config gets the complete pairs, in
 * order, each keeping any other keys it was stored with (a local gateway's endpoint, say), so an
 * edit here never rewrites what it does not show. Legacy `provider/model` strings are read too.
 */

import type { Json, ModelCatalog } from '@hermes/wire'
import { IconArrowDown, IconArrowUp, IconPlus, IconX } from '@tabler/icons-react'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { useScopeCatalog } from './model-catalog'
import { Choice } from '../controls'
import { useConfigValue } from '../fields'

interface Entry {
  readonly provider: string
  readonly model: string
  /** The entry's other keys, written back unchanged. */
  readonly rest: Readonly<Record<string, Json>>
}

interface Row {
  readonly id: number
  readonly entry: Entry
}

const KEY = 'fallback_providers'

const parse = (value: Json | undefined): readonly Entry[] =>
  !Array.isArray(value)
    ? []
    : value.map(item => {
        if (item !== null && typeof item === 'object' && !Array.isArray(item)) {
          const { provider, model, ...rest } = item
          return { provider: String(provider ?? ''), model: String(model ?? ''), rest }
        }
        if (typeof item === 'string') {
          const slash = item.indexOf('/')
          return slash > 0
            ? { provider: item.slice(0, slash), model: item.slice(slash + 1), rest: {} }
            : { provider: '', model: item, rest: {} }
        }
        return { provider: '', model: '', rest: {} }
      })

const complete = (entries: readonly Entry[]): readonly Entry[] =>
  entries.filter(entry => entry.provider !== '' && entry.model !== '')

const toJson = (entry: Entry): Json => ({ ...entry.rest, provider: entry.provider, model: entry.model })

const same = (a: readonly Entry[], b: readonly Entry[]): boolean =>
  JSON.stringify(a.map(toJson)) === JSON.stringify(b.map(toJson))

/** How many complete fallbacks the scoped config holds. */
export const fallbackCount = (value: Json | undefined): number => complete(parse(value)).length
export const useFallbackCount = (): number => fallbackCount(useConfigValue(KEY).value)

const modelsOf = (catalog: ModelCatalog | null, provider: string) =>
  (catalog?.providers.find(entry => entry.id === provider)?.models ?? []).map(model => ({
    value: model.id,
    label: model.name,
  }))

export const FallbackEditor = ({ variant }: { readonly variant: 'card' | 'inline' }) => {
  const { t } = useServices()
  const [catalog] = useScopeCatalog()
  const { value, set } = useConfigValue(KEY)
  const next = useRef(0)
  const wrap = (entries: readonly Entry[]): readonly Row[] =>
    entries.map(entry => {
      next.current += 1
      return { id: next.current, entry }
    })
  const [rows, setRows] = useState<readonly Row[]>(() => wrap(parse(value)))
  const sent = useRef<readonly Entry[]>(parse(value))
  useEffect(() => {
    const stored = parse(value)
    // Our own write echoing back keeps the rows being filled in; anything else replaces them.
    if (same(stored, sent.current)) return
    sent.current = stored
    setRows(wrap(stored))
    // oxlint-disable-next-line react-hooks/exhaustive-deps -- `wrap` only numbers rows
  }, [value])

  const commit = (changed: readonly Row[]): void => {
    setRows(changed)
    const chain = complete(changed.map(row => row.entry))
    if (same(chain, sent.current)) return
    sent.current = chain
    set(chain.map(toJson))
  }
  const update = (index: number, patch: Partial<Entry>): void =>
    commit(rows.map((row, at) => (at === index ? { ...row, entry: { ...row.entry, ...patch } } : row)))
  const move = (index: number, delta: -1 | 1): void => {
    const target = index + delta
    if (target < 0 || target >= rows.length) return
    const changed = [...rows]
    const [moved] = changed.splice(index, 1)
    if (moved !== undefined) changed.splice(target, 0, moved)
    commit(changed)
  }
  const add = (): void => commit([...rows, ...wrap([{ provider: '', model: '', rest: {} }])])
  const providers = (catalog?.providers ?? []).map(entry => ({ value: entry.id, label: entry.name }))

  const list = rows.map((row, index) => (
    <div className="s-fallback-row" key={row.id}>
      <span className="s-fallback-steps">
        <button
          aria-label={`Move fallback ${index + 1} up`}
          className="s-icon"
          disabled={index === 0}
          onClick={() => move(index, -1)}
          type="button"
        >
          <IconArrowUp size={12} />
        </button>
        <button
          aria-label={`Move fallback ${index + 1} down`}
          className="s-icon"
          disabled={index === rows.length - 1}
          onClick={() => move(index, 1)}
          type="button"
        >
          <IconArrowDown size={12} />
        </button>
      </span>
      <Choice
        label={`Fallback ${index + 1} ${t.t('settings.model.provider')}`}
        onChange={provider => update(index, { provider, model: '' })}
        options={providers}
        placeholder={t.t('settings.model.provider')}
        value={row.entry.provider}
      />
      <Choice
        label={`Fallback ${index + 1} ${t.t('settings.model.model')}`}
        onChange={model => update(index, { model })}
        options={modelsOf(catalog, row.entry.provider)}
        placeholder={t.t('settings.model.model')}
        value={row.entry.model}
      />
      <button
        aria-label={t.t('common.remove')}
        className="s-icon"
        onClick={() => commit(rows.filter((_, at) => at !== index))}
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
        {list}
        <button className="s-add-row" onClick={add} type="button">
          <IconPlus aria-hidden size={16} />
          <span>{t.t('settings.model.fallbackAdd')}</span>
        </button>
      </>
    )
  return (
    <div className="s-fallback-list">
      {rows.length === 0 && <p className="s-note">{t.t('settings.model.fallbackEmpty')}</p>}
      {list}
      <div>
        <button className="s-add-link" onClick={add} type="button">
          <IconPlus size={14} />
          <span>{t.t('settings.model.fallbackAdd')}</span>
        </button>
      </div>
    </div>
  )
}

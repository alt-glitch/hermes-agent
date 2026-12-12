import { composing } from '../core/ime'
import type { AutomationBlueprint } from '@hermes/wire'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'

const categories = ['daily', 'weekly', 'email', 'general'] as const
const rank = (value: string): number => {
  const position = categories.findIndex(group => group === value)
  return position === -1 ? categories.length : position
}

type CatalogEntry = Pick<
  AutomationBlueprint,
  'key' | 'title' | 'description' | 'category' | 'plugin' | 'tags'
>

export const templatesByCategory = (catalog: readonly CatalogEntry[], query: string) => {
  const byCategory = new Map<string, CatalogEntry[]>()
  const terms = query.toLocaleLowerCase().trim().split(/\s+/)
  for (const template of catalog) {
    const { category, title, description, plugin, tags } = template
    const text = [category, title, description, plugin, ...tags].join(' ').toLocaleLowerCase()
    if (!terms.every(term => text.includes(term))) continue
    const group = byCategory.get(category)
    if (group) group.push(template)
    else byCategory.set(category, [template])
  }
  return [...byCategory.entries()].toSorted(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
}

const label = (row: CatalogEntry) => (row.plugin ? row.title + ' · ' + row.plugin : row.title)

export const TemplatePicker = ({
  catalog,
  selected,
  disabled,
  choose,
}: {
  readonly catalog: readonly AutomationBlueprint[]
  readonly selected: string
  readonly disabled: boolean
  readonly choose: (key: string) => void
}) => {
  const { t } = useServices()
  const [searching, setSearching] = useState(false)
  const [query, setQuery] = useState('')
  const field = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (searching) field.current?.focus()
  }, [searching])
  const title = (category: string) => {
    const builtin = categories.find(value => value === category)
    return builtin ? t.t(`features.routines.templateCategories.${builtin}`) : category
  }
  const groups = templatesByCategory(catalog, searching ? query : '')
  const pick = (key: string) => {
    choose(key)
    setSearching(false)
    setQuery('')
  }
  return (
    <div className="cron-field">
      <div className="cron-picker-row">
        <label className="cron-field">
          <span className="cron-field-label">{t.t('cron.blueprints.startFrom')}</span>
          {searching ? (
            <input
              type="search"
              ref={field}
              className="app-dialog-input cron-template-query"
              value={query}
              onChange={event => setQuery(event.target.value)}
              placeholder={t.t('features.routines.searchTemplates')}
              onKeyDown={event => {
                if (event.key === 'Enter' && !composing(event.nativeEvent)) {
                  event.preventDefault()
                  const first = groups[0]?.[1][0]
                  if (first) pick(first.key)
                }
              }}
            />
          ) : (
            <select
              className="app-dialog-input"
              disabled={disabled}
              value={selected}
              onChange={event => pick(event.target.value)}
            >
              <option value="custom">{t.t('cron.blueprints.custom')}</option>
              {groups.map(([key, rows]) => (
                <optgroup key={key} label={title(key)}>
                  {rows.map(row => (
                    <option value={row.key} key={row.key}>
                      {label(row)}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
          )}
        </label>
        <button
          className="routines-icon cron-browse"
          aria-label={t.t(searching ? 'common.close' : 'features.routines.searchTemplates')}
          type="button"
          disabled={disabled}
          aria-expanded={searching}
          onClick={() => setSearching(!searching)}
        >
          <Codicon name={searching ? 'close' : 'search'} />
        </button>
      </div>
      {searching && (
        <div className="cron-templates">
          {!groups.length && <p role="status">{t.t('features.routines.noTemplates')}</p>}
          {groups.map(([key, rows]) => (
            <section key={key}>
              <h3>{title(key)}</h3>
              {rows.map(row => (
                <button type="button" key={row.key} onClick={() => pick(row.key)}>
                  <strong>{label(row)}</strong>
                  <span>{row.description}</span>
                </button>
              ))}
            </section>
          ))}
        </div>
      )}
    </div>
  )
}

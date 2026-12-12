/** Schema-driven automation setup, sharing the manual editor's delivery choices. */
import type { AutomationBlueprint, BlueprintField } from '@hermes/wire'

import { useServices } from '../app/services'
import { usePageRead } from '../overlay/read'
import type { CronPage } from './store'

/** Discovery only adds choices. A route absent from this gateway remains editable and selected. */
export const Destinations = ({
  page,
  value,
  change,
  scriptOnly,
  disabled,
}: {
  readonly page: CronPage
  readonly value: string
  readonly change: (deliver: string) => void
  readonly scriptOnly: boolean
  readonly disabled: boolean
}) => {
  const { t } = useServices()
  const { state, reload } = usePageRead(async () => (await page.client()).call('cron.targets'))
  const selected = new Set(
    value
      .split(',')
      .map(part => part.trim())
      .filter(Boolean),
  )
  if (!selected.size) selected.add('local')
  const known = new Map(state.value?.targets.map(item => [item.id, item]))
  const available = new Set(['local', ...(scriptOnly ? [] : ['inbox']), ...known.keys(), ...selected])
  if (scriptOnly && !selected.has('inbox')) available.delete('inbox')
  return (
    <fieldset className="cron-field" disabled={disabled}>
      <legend className="cron-field-label">{t.t('cron.deliverLabel')}</legend>
      <div className="cron-destinations">
        {Array.from(available, id => {
          const target = known.get(id)
          const label =
            id === 'local'
              ? t.t('cron.deliveryLabels.local')
              : id === 'inbox'
                ? t.t('inbox.title')
                : (target?.name ?? id)
          return (
            <label key={id}>
              <input
                type="checkbox"
                value={id}
                checked={selected.has(id)}
                onChange={event => {
                  const next = new Set(selected)
                  if (event.currentTarget.checked) next.add(id)
                  else if (next.size > 1) next.delete(id)
                  change([...next].join(','))
                }}
              />
              <span>
                {label}
                {target?.home_target_set === false && (
                  <span className="cron-field-hint"> — {t.t('cron.deliverNeedsHomeChannel')}</span>
                )}
              </span>
            </label>
          )
        })}
        {state.status === 'failed' && (
          <button type="button" className="panel-action" onClick={() => void reload()}>
            {t.t('common.retry')}
          </button>
        )}
      </div>
    </fieldset>
  )
}

export const valueOf = (field: BlueprintField): string => {
  const fallback = field.default ?? ''
  return field.name === 'deliver' && (!fallback || fallback === 'origin') ? 'local' : fallback
}

export const BlueprintFields = ({
  page,
  template,
  values,
  disabled,
  change,
}: {
  readonly page: CronPage
  readonly template: AutomationBlueprint
  readonly values: Readonly<Record<string, string>>
  readonly disabled: boolean
  readonly change: (next: Record<string, string>) => void
}) => {
  const { t } = useServices()
  return (
    <>
      <p className="cron-field-hint">{template.description}</p>
      {template.fields.map(field => {
        const value = values[field.name] ?? valueOf(field)
        const set = (next: string) => change({ ...values, [field.name]: next })
        if (field.name === 'deliver')
          return (
            <Destinations
              key={field.name}
              page={page}
              value={value}
              disabled={disabled}
              change={set}
              scriptOnly={false}
            />
          )
        const select =
          field.type === 'weekdays' || (field.type === 'enum' && field.strict && field.options.length > 0)
        return (
          <label key={field.name} className="cron-field">
            <span className="cron-field-label">
              {field.label}
              {field.optional && <span className="cron-field-optional"> {t.t('cron.optional')}</span>}
            </span>
            {select ? (
              <select
                name={field.name}
                className="app-dialog-input"
                disabled={disabled}
                onChange={event => set(event.currentTarget.value)}
                value={value}
              >
                {(field.optional || !field.default) && <option value="">—</option>}
                {field.options.map(option => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            ) : (
              <input
                name={field.name}
                type={field.type === 'time' ? 'time' : 'text'}
                disabled={disabled}
                className="app-dialog-input"
                placeholder={field.help || field.label}
                value={value}
                onChange={event => set(event.currentTarget.value)}
              />
            )}
            {field.help && field.type !== 'text' && <span className="cron-field-hint">{field.help}</span>}
          </label>
        )
      })}
    </>
  )
}

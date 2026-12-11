/**
 * Config fields as data, and the one row that draws any of them bound to the profile's config.
 *
 * A field names a config key and the control it takes. Its label and description are the
 * catalog's `settings.fieldLabels.<key>` / `settings.fieldDescriptions.<key>` with each key
 * segment camel-cased (`display.show_reasoning` -> `display.showReasoning`); a key the catalog
 * does not name is labelled from its last segment, as main does.
 */

import type { Json } from '@hermes/wire'
import type { ReactNode } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import type { MessageKey } from '../i18n/types'
import type { Translator } from '../i18n/load'
import { say, type Label } from './catalog'
import { Choice, NumberBox, TextBox, Toggle } from './controls'
import { pendingKey, pick } from './store'
import { SettingRow } from './row'

export interface OptionDef {
  readonly value: string
  /** Omitted: the value with its first letter capitalised (`stash` -> `Stash`). */
  readonly label?: Label
}

interface FieldBase {
  readonly key: string
  readonly label?: Label
  /** `null`: no description even when the catalog has one. */
  readonly description?: Label | null
}

export type FieldDef =
  | (FieldBase & { readonly kind: 'switch' })
  | (FieldBase & {
      readonly kind: 'select'
      readonly options: readonly OptionDef[]
      /** Shown when the value is empty and no option is empty (the timezone search). */
      readonly placeholder?: Label
      readonly variant?: 'default' | 'search'
    })
  | (FieldBase & { readonly kind: 'number' })
  | (FieldBase & { readonly kind: 'text' })
  /** A list edited as comma-separated text. */
  | (FieldBase & { readonly kind: 'list' })

const camel = (segment: string): string => segment.replace(/_([a-z0-9])/g, (_, c: string) => c.toUpperCase())

const catalogKey = (base: string, key: string): MessageKey =>
  `${base}.${key.split('.').map(camel).join('.')}` as MessageKey

const humanize = (key: string): string =>
  (key.split('.').at(-1) ?? key)
    .split('_')
    .map(word => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ')

/** The catalog's message, or null when no locale file has `key` (the translator echoes it). */
const lookup = (t: Translator, key: MessageKey): string | null => {
  const text = t.t(key)
  return text === key ? null : text
}

export const fieldLabel = (t: Translator, field: FieldBase): string =>
  field.label === undefined
    ? (lookup(t, catalogKey('settings.fieldLabels', field.key)) ?? humanize(field.key))
    : say(t, field.label)

export const fieldDescription = (t: Translator, field: FieldBase): string | null => {
  if (field.description === null) return null
  if (field.description !== undefined) return say(t, field.description)
  return lookup(t, catalogKey('settings.fieldDescriptions', field.key))
}

const optionLabel = (t: Translator, option: OptionDef): string =>
  option.label === undefined
    ? option.value.charAt(0).toUpperCase() + option.value.slice(1)
    : say(t, option.label)

/** One config key of the scoped profile (or of `owner`, for pages that are not scoped): what is
 *  shown, and how to change it. */
export const useConfigValue = (
  key: string,
  owner?: string,
): { readonly value: Json | undefined; set(next: Json): void } => {
  const { settings } = useServices()
  const scope = useStore(settings.scope)
  const profile = owner ?? scope
  const config = useStore(settings.config(profile).state, state => state.value)
  const fallback = useStore(settings.schema.state, state => state.value?.get(key)?.default)
  const pending = useStore(settings.pending, map => map.get(pendingKey(profile, key)))
  const stored = config === null ? undefined : pick(config.values, key)
  return {
    value: pending ?? stored ?? fallback,
    set: next => void settings.write(profile, key, next),
  }
}

const asText = (value: Json | undefined): string =>
  typeof value === 'string' ? value : typeof value === 'number' ? String(value) : ''

const FieldControl = ({ field, label }: { readonly field: FieldDef; readonly label: string }) => {
  const { t } = useServices()
  const { value, set } = useConfigValue(field.key)
  const notSet = t.t('settings.config.notSet')
  switch (field.kind) {
    case 'switch':
      return <Toggle checked={value === true} label={label} onChange={set} />
    case 'select':
      return (
        <Choice
          onChange={set}
          options={field.options.map(option => ({ value: option.value, label: optionLabel(t, option) }))}
          placeholder={field.placeholder === undefined ? undefined : say(t, field.placeholder)}
          value={asText(value)}
          variant={field.variant}
        />
      )
    case 'number':
      return (
        <NumberBox
          onCommit={next => set(next)}
          placeholder={notSet}
          value={typeof value === 'number' ? value : null}
        />
      )
    case 'text':
      return <TextBox onCommit={set} placeholder={notSet} value={asText(value)} />
    case 'list':
      return (
        <TextBox
          onCommit={next =>
            set(
              next
                .split(',')
                .map(item => item.trim())
                .filter(item => item !== ''),
            )
          }
          placeholder={t.t('settings.config.commaSeparated')}
          value={Array.isArray(value) ? value.map(item => asText(item)).join(', ') : ''}
        />
      )
  }
}

export const FieldRow = ({ field }: { readonly field: FieldDef }) => {
  const { t } = useServices()
  const label = fieldLabel(t, field)
  return (
    <SettingRow
      control={<FieldControl field={field} label={label} />}
      description={fieldDescription(t, field)}
      kind={field.kind}
      label={label}
    />
  )
}

/** A row the page draws itself (a custom control, an explainer) in the same frame. */
export interface CustomRow {
  readonly kind: 'custom'
  readonly render: () => ReactNode
}

export type RowDef = FieldDef | CustomRow

/** Whether the scoped profile's config and the schema are read: until then no value is known,
 *  and a control drawn now would show a default the user may not have. */
export const useConfigReady = (owner?: string): boolean => {
  const { settings } = useServices()
  const scope = useStore(settings.scope)
  const profile = owner ?? scope
  const config = useStore(settings.config(profile).state, state => state.value !== null)
  const schema = useStore(settings.schema.state, state => state.value !== null)
  return config && schema
}

export const Rows = ({ rows }: { readonly rows: readonly RowDef[] }) =>
  !useConfigReady() ? null : (
    <>
      {rows.map((row, index) =>
        row.kind === 'custom' ? (
          <div className="s-custom" key={`custom-${index}`}>
            {row.render()}
          </div>
        ) : (
          <FieldRow field={row} key={row.key} />
        ),
      )}
    </>
  )

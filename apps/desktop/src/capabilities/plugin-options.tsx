import { isJsonArray, parseJson, type Json, type PluginInfo, type PluginSetting } from '@hermes/wire'
import { useState } from 'react'

import { useServices } from '../app/services'
import { Button } from '../ui/button'
import { Input } from '../ui/input'
import { Switch } from '../ui/switch'
import { Textarea } from '../ui/textarea'

export interface Options {
  readonly values: Readonly<Record<string, Json>>
  readonly secrets: readonly { readonly name: string; readonly value: string }[]
}

const initial = (field: PluginSetting) => {
  if (field.type === 'secret' || field.value === null) return ''
  return field.type === 'list' ? JSON.stringify(field.value, null, 2) : String(field.value)
}

const settingValue = (field: PluginSetting, raw: string): Json => {
  switch (field.type) {
    case 'boolean':
      return raw === 'true'
    case 'string':
      return raw
    case 'number':
    case 'integer': {
      if (raw.trim() === '') return null
      const number = Number(raw)
      if (field.type === 'integer' ? Number.isSafeInteger(number) : Number.isFinite(number)) return number
      throw new Error(`Enter a valid ${field.type} for ${field.label}.`)
    }
    case 'list': {
      if (raw.trim() === '') return null
      const list = parseJson(raw)
      if (isJsonArray(list)) return list
      throw new Error(`Enter a JSON array for ${field.label}.`)
    }
    case 'secret':
      throw new Error('Credentials belong in the agent’s .env file.')
  }
}

/** Only touched fields are sent. Keep credentials out of the settings payload. */
const changes = (fields: readonly PluginSetting[], draft: ReadonlyMap<string, string>): Options => {
  const secrets = []
  const values: [string, Json][] = []
  for (const field of fields) {
    const raw = draft.get(field.key)
    if (raw === undefined || raw === initial(field)) continue
    if (field.type === 'secret') {
      if (raw !== '') secrets.push({ name: field.env, value: raw })
    } else values.push([field.key, settingValue(field, raw)])
  }
  return { values: Object.fromEntries(values), secrets }
}

interface Props {
  readonly plugin: PluginInfo
  readonly disabled: boolean
  readonly save: (changes: Options) => void
}

export const PluginOptions = ({ plugin, disabled, save }: Props) => {
  const { t } = useServices()
  const [draft, setDraft] = useState<ReadonlyMap<string, string>>(new Map())
  const [error, setError] = useState<string | null>(null)
  const submit = () => {
    try {
      const options = changes(plugin.settings, draft)
      if (!options.secrets.length && !Object.keys(options.values).length) {
        setError(t.t('skills.bulkNoChange'))
        return
      }
      setError(null)
      save(options)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    }
  }
  return (
    <form
      className="grid gap-4"
      onSubmit={event => {
        event.preventDefault()
        submit()
      }}
    >
      {plugin.settings.map(field => {
        const value = draft.get(field.key) ?? initial(field)
        const change = (raw: string) => setDraft(current => new Map(current).set(field.key, raw))
        const attr = { name: field.key, disabled, 'aria-label': field.label }
        const secret = field.type === 'secret'
        return (
          <label key={field.key} className="grid gap-1 text-xs">
            {field.label}
            {secret ? (
              <Input
                {...attr}
                type="password"
                placeholder={field.has_value ? t.t('skills.plugins.settingsForm.secretSet') : ''}
                value={value}
                onChange={event => change(event.currentTarget.value)}
              />
            ) : field.choices.length ? (
              <select
                {...attr}
                className="rounded border p-2"
                value={value}
                onChange={event => change(event.currentTarget.value)}
              >
                {field.value === null && (
                  <option disabled value="">
                    {t.t('common.choose')}
                  </option>
                )}
                {field.choices.map(choice => (
                  <option key={String(choice)} value={String(choice)}>
                    {String(choice)}
                  </option>
                ))}
              </select>
            ) : field.type === 'boolean' ? (
              <Switch
                {...attr}
                checked={value === 'true'}
                onCheckedChange={checked => change(String(checked))}
              />
            ) : field.type === 'list' ? (
              <Textarea
                {...attr}
                className="font-mono"
                value={value}
                onChange={event => change(event.currentTarget.value)}
              />
            ) : (
              <Input
                {...attr}
                type={field.type === 'string' ? 'text' : 'number'}
                step={field.type === 'integer' ? '1' : 'any'}
                value={value}
                onChange={event => change(event.currentTarget.value)}
              />
            )}
            <small className="text-muted-foreground">{field.description}</small>
            {secret && <small>{t.t('skills.plugins.settingsForm.secretStoredAs', { env: field.env })}</small>}
          </label>
        )
      })}
      {error && (
        <p role="alert" className="cap-error">
          {error}
        </p>
      )}
      <Button type="submit" disabled={disabled || !draft.size}>
        {t.t('skills.plugins.settingsForm.save')}
      </Button>
    </form>
  )
}

/** Only a provider + model and the row's identity cross the wire. The server owns
 * every additional route option, including private fields that config.get omits. */
import { isJsonObject, type FallbackEdit, type Json, type ModelChoice } from '@hermes/wire'

export interface FallbackRow extends ModelChoice {
  readonly original: number | null
  readonly id: number
}

export const fallbackRows = (value: Json | undefined): readonly FallbackRow[] => {
  const raw = Array.isArray(value) ? value : value === null || value === undefined ? [] : [value]
  return raw.map((item, original) => {
    if (isJsonObject(item))
      return {
        original,
        id: original,
        provider: typeof item['provider'] === 'string' ? item['provider'] : '',
        model: typeof item['model'] === 'string' ? item['model'] : '',
      }
    const text = typeof item === 'string' ? item : ''
    const slash = text.indexOf('/')
    return slash > 0
      ? { original, id: original, provider: text.slice(0, slash), model: text.slice(slash + 1) }
      : { original, id: original, provider: '', model: text }
  })
}

const complete = ({ provider, model }: ModelChoice) => provider.trim() !== '' && model.trim() !== ''
export const fallbackCount = (value: Json | undefined): number => fallbackRows(value).filter(complete).length

/** Keep pending picks on screen through a save. An incomplete replacement retains
 * its old route until both fields are filled or the user explicitly removes it. */
export const fallbackEdits = (stored: readonly FallbackRow[], draft: readonly FallbackRow[]) => {
  const entries: FallbackEdit[] = []
  const saved = draft.map(row => {
    if (!complete(row) && row.original === null) return row
    const { original, provider, model } = row
    const old = original === null ? undefined : stored[original]
    const changed = complete(row) && (old?.provider !== provider || old.model !== model)
    entries.push(changed ? { original, choice: { provider, model } } : { original })
    return { ...row, original: entries.length - 1 }
  })
  const changed =
    entries.length !== stored.length ||
    entries.some((entry, index) => entry.original !== index || entry.choice)
  return { entries, saved, changed }
}

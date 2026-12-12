import { isJsonObject, parseJson, type Json, type JsonObject } from '@hermes/wire'
import { pick, type ConfigView } from './store'

/** Config.set addresses fields by dotted paths. Dictionaries with literal
 * dots, such as telemetry attributes and model IDs, must remain intact. */
export function flatten(value: JsonObject): Record<string, Json> {
  const fields = new Map<string, Json>()
  const visit = (object: JsonObject, prefix: string) => {
    for (const [key, item] of Object.entries(object)) {
      const path = prefix + key
      if (!key.trim() || path.startsWith('_') || path.split('.').some(part => !part.trim()))
        throw new Error('Invalid configuration key ' + path)
      if (isJsonObject(item) && !Object.keys(item).some(name => name.includes('.'))) {
        visit(item, path + '.')
      } else {
        if (fields.has(path)) throw new Error('Duplicate configuration key ' + path)
        fields.set(path, item)
      }
    }
  }
  visit(value, '')
  for (const key of fields.keys()) {
    const parts = key.split('.')
    while (parts.length > 1) {
      parts.pop()
      const parent = parts.join('.')
      if (fields.has(parent)) throw new Error('Overlapping configuration keys ' + parent + ' and ' + key)
    }
  }
  return Object.fromEntries(fields)
}

/** Capture the revision before opening a file chooser. A later conflict
 * must be shown to the user, never retried over another window's settings. */
export async function importFile(
  current: ConfigView,
  read: () => Promise<string | null>,
  write: (changes: JsonObject, revision: string) => Promise<void>,
  invalid: string,
) {
  const text = await read()
  if (text === null) return false
  const parsed = parseJson(text)
  if (!isJsonObject(parsed)) throw new Error(invalid)
  const changes = flatten(parsed)
  for (const [key, value] of Object.entries(changes)) {
    if (JSON.stringify(pick(current.values, key)) === JSON.stringify(value)) delete changes[key]
  }
  if (Object.keys(changes).length) await write(changes, current.revision)
  return true
}

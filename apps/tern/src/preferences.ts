// Panes in one profile share hermes-tern/settings.json. Re-read before each
// patch to preserve another pane's changes and keys newer clients understand.
import { randomUUID } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { isJsonObject, parseJson, type JsonObject } from '@hermes/wire'

function file(home: string) {
  return join(home, 'hermes-tern', 'settings.json')
}

function read(path: string): JsonObject {
  if (!existsSync(path)) return {}
  const data = parseJson(readFileSync(path, 'utf8'))
  if (!isJsonObject(data))
    throw new Error('Check the JSON in hermes-tern/settings.json before changing display preferences.')
  return data
}

export function preferences(home: string) {
  let data: JsonObject = {}
  try {
    data = read(file(home))
  } catch {
    // Corrupt preferences must never stop the chat opening.
  }
  const charts = data['jobCharts']
  const theme = data['theme']
  return {
    theme: theme === 'nous' || theme === 'skin' ? theme : 'tern',
    full: data['reasoningFull'] === true,
    thoughts: data['thoughts'] !== false,
    charts: charts === true ? 'auto' : charts === false ? 'off' : 'manual',
  } as const
}

export type Theme = ReturnType<typeof preferences>['theme']

export function savePreference(
  home: string,
  change: { theme: Theme } | { thoughts: boolean } | { reasoningFull: boolean },
) {
  const path = file(home)
  const next = { ...read(path), ...change }
  mkdirSync(dirname(path), { recursive: true, mode: 0o700 })
  const tmp = path + '.' + randomUUID() + '.tmp'
  try {
    writeFileSync(tmp, JSON.stringify(next, null, 2) + '\n', { mode: 0o600, flag: 'wx' })
    renameSync(tmp, path)
  } finally {
    rmSync(tmp, { force: true })
  }
}

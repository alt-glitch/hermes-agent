import { randomUUID } from 'node:crypto'
import { mkdirSync, renameSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import type { Launch } from './launch'

type Suffix = '.json' | '.prs.json'

export function paneFile(spec: Launch, suffix: Suffix) {
  const id = spec.tern['TERN_PANE']
  return typeof id === 'string' && /^\d+$/.test(id)
    ? join(spec.home, 'plugin-data/hermes-tern/panes', id + suffix)
    : null
}

export function writePaneFile(spec: Launch, suffix: Suffix, data: string) {
  const file = paneFile(spec, suffix)
  if (!file) return null
  mkdirSync(dirname(file), { recursive: true, mode: 0o700 })
  const temp = file + '.' + randomUUID() + '.tmp'
  writeFileSync(temp, data, { mode: 0o600, flag: 'wx' })
  renameSync(temp, file)
  return file
}

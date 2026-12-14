/**
 * The old bundle's OSC 7501 writer: it runs under Node without OpenTUI, so it encodes the record the
 * way OpenTUI's `setProgramStatus` does for the terminal UI (main's encodeProgramStatus). Goes with
 * the old bundle.
 */

import type { ProgramStatus } from '../run/reports'

export function statusSequence(record: ProgramStatus): string {
  if (record.state === 'clear') return '\x1b]7501;state=clear\x1b\\'
  const pairs = [`state=${record.state}`, 'app=hermes']
  if (record.state === 'blocked' && record.kind !== undefined) pairs.push(`kind=${record.kind}`)
  if (record.message !== undefined)
    pairs.push(`msg=${Buffer.from(record.message, 'utf8').toString('base64')}`)
  return `\x1b]7501;${pairs.join(':')}\x1b\\`
}

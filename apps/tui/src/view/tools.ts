/**
 * How a tool call is labelled: the tool's name title-cased and its main argument in quotes,
 * `Terminal("ls -la")`, `Read File("app.ts")`, cut to 64 cells. Which argument is the main one is
 * a table (main computes the same preview in `agent/display.py`; see the plan, "needs from rpc").
 */

import { field, isJsonArray, isJsonObject, parseJson, type Json, type JsonObject } from '@hermes/wire'
import { truncate } from '../text/width'

const MAIN_ARGUMENT: Readonly<Record<string, readonly string[]>> = {
  terminal: ['command'],
  process: ['action', 'session_id'],
  read_file: ['path'],
  write_file: ['path'],
  patch: ['path'],
  search_files: ['pattern', 'query'],
  web_search: ['query'],
  web_extract: ['urls', 'url'],
  browser_navigate: ['url'],
  browser_exec: ['code', 'command'],
  execute_code: ['code'],
  delegate_task: ['goal', 'task'],
  memory: ['action'],
  skill_view: ['name'],
  skills_list: ['category'],
  send_message: ['target', 'message'],
  todo: ['todos'],
}

function titleCase(name: string): string {
  return name
    .split('_')
    .filter(Boolean)
    .map(word => word[0]?.toUpperCase() + word.slice(1))
    .join(' ')
}

function parseArgs(args: string): JsonObject {
  const value = parseJson(args)
  return isJsonObject(value) ? value : {}
}

function asText(value: Json | undefined): string | null {
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (isJsonArray(value) && value.length > 0) return asText(value[0])
  return null
}

function preview(name: string, args: JsonObject): string {
  if (name === 'clarify') {
    // The first question labels the call, however many were asked.
    const questions = args['questions']
    const first = isJsonArray(questions) ? questions[0] : undefined
    if (isJsonObject(first)) return asText(field(first, 'question')) ?? ''
    return asText(args['question']) ?? ''
  }
  for (const key of MAIN_ARGUMENT[name] ?? []) {
    const text = asText(args[key])
    if (text !== null) return text
  }
  for (const value of Object.values(args)) {
    const text = asText(value)
    if (text !== null) return text
  }
  return ''
}

export function toolLabel(name: string, args: string): string {
  const shown = preview(name, parseArgs(args)).replace(/\s+/g, ' ').trim()
  return `${titleCase(name)}(${JSON.stringify(truncate(shown, 64))})`
}

/** `~N tokens` as main estimates a call: the arguments' characters over four. */
export function argumentTokens(args: string): number {
  const value = parseJson(args)
  // Not JSON: count it as sent.
  const compact = value === undefined ? args : JSON.stringify(value)
  return Math.floor(compact.length / 4)
}

/** `(3.4s)` under ten seconds, `(12s)` above. */
export function duration(ms: number): string {
  const s = Math.max(0, ms) / 1000
  return s < 10 ? `${s.toFixed(1)}s` : `${Math.round(s)}s`
}

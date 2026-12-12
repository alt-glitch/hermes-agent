/**
 * What a tool call's row says: "Searching files" while it runs, "Searched files" once done, or a
 * title made from its arguments ("Running rm -rf build/", "Read app.ts", "Searched “query”").
 * The words are the catalog's (`assistant.tool.*`); which word goes where follows main's rules.
 */

import type { ToolEnd } from '@hermes/wire'
import type { ToolView } from '../transcript/types'
import type { Translator } from '../i18n/load'
import type { MessageKey } from '../i18n/types'

/** A catalog key built from a tool name; the catalog holds every name in `TITLED`. */
const catalogKey = (path: string): MessageKey => path as MessageKey

export interface ToolTitle {
  readonly title: string
}

/** Tools the catalog names one by one (`assistant.tool.titles.<name>`). */
const TITLED: ReadonlySet<string> = new Set([
  'browser_click',
  'browser_fill',
  'browser_navigate',
  'browser_snapshot',
  'browser_take_screenshot',
  'browser_type',
  'clarify',
  'cronjob',
  'edit_file',
  'execute_code',
  'image_generate',
  'list_files',
  'memory',
  'patch',
  'read_file',
  'search_files',
  'session_search_recall',
  'terminal',
  'todo',
  'vision_analyze',
  'web_extract',
  'web_search',
  'write_file',
])

const PREFIXES = [
  { prefix: 'browser_', label: 'browser' },
  { prefix: 'web_', label: 'web' },
] as const

const FILE_EDIT_TOOLS: ReadonlySet<string> = new Set(['write_file', 'edit_file', 'patch'])

const capitalize = (word: string): string => word.charAt(0).toUpperCase() + word.slice(1)

const humanize = (name: string): string =>
  name
    .replace(/^browser_/, '')
    .replace(/^web_/, '')
    .split('_')
    .filter(Boolean)
    .map(capitalize)
    .join(' ') || name

const parseArgs = (raw: string): Record<string, unknown> => {
  try {
    const value: unknown = JSON.parse(raw)
    return typeof value === 'object' && value !== null && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : {}
  } catch {
    return {}
  }
}

const firstString = (args: Record<string, unknown>, keys: readonly string[]): string => {
  for (const key of keys) {
    const value = args[key]
    if (typeof value === 'string' && value.trim() !== '') return value.trim()
  }
  return ''
}

/** One line, at most `max` characters. */
export const compact = (value: string, max: number): string => {
  const line = value.replace(/\s+/g, ' ').trim()
  return line.length > max ? `${line.slice(0, max - 1)}…` : line
}

const basename = (path: string): string => path.split(/[\\/]/).findLast(Boolean) ?? path

const hostname = (url: string): string => {
  try {
    return new URL(url).hostname
  } catch {
    return url
  }
}

const firstUrl = (args: Record<string, unknown>): string => {
  const direct = firstString(args, ['url', 'urls'])
  if (direct !== '') return direct
  const list = args['urls']
  return Array.isArray(list) && typeof list[0] === 'string' ? list[0] : ''
}

/** Plumbing an agent wraps real work in (`cd x && cmd 2>&1 | tail`): show the command itself. */
const SILENT_HEADS: ReadonlySet<string> = new Set(['cd', 'echo', 'set', 'export', 'true', 'pwd', 'source'])

const cleanSegment = (segment: string): string =>
  segment
    .replace(/\s*\|\s*(head|tail|wc|grep|sort|uniq|cat|less|more)\b.*$/, '')
    .replace(/\s*\d?>&?\d?\s*\S+/g, '')
    .replace(/^(\w+=\S*\s+)+/, '')
    .trim()

export const summarizeCommand = (raw: string): string => {
  const original = raw.trim()
  const segments = original.split(/\s*(?:&&|\|\||;)\s*/).filter(Boolean)
  if (segments.length <= 1) return cleanSegment(original) || original
  const core = segments.map(cleanSegment).filter(s => s !== '' && !SILENT_HEADS.has(s.split(/\s/)[0] ?? ''))
  if (core.length === 0) return original
  if (core.length === 1) return core[0] ?? original
  return `${core[0]} + ${core.length - 1} ${core.length === 2 ? 'command' : 'commands'}`
}

const withoutLeadingAction = (value: string, action: string): string => {
  const text = value.trimStart()
  const boundary = text.search(/\s/)
  if (boundary < 0) return value
  return text.slice(0, boundary).toLowerCase() === action.trim().toLowerCase()
    ? text.slice(boundary + 1).trimStart()
    : value
}

/** The generic words for a tool, from the catalog or built from its name. */
const generic = (t: Translator, name: string, done: boolean): string => {
  if (TITLED.has(name)) return t.t(catalogKey(`assistant.tool.titles.${name}.${done ? 'done' : 'pending'}`))
  const action = humanize(name)
  const prefix = PREFIXES.find(p => name.startsWith(p.prefix))
  if (prefix !== undefined) {
    const label = t.t(catalogKey(`assistant.tool.prefixes.${prefix.label}`))
    return done
      ? t.t('assistant.tool.titleTemplates.prefixedDone', { prefix: label, action })
      : t.t('assistant.tool.titleTemplates.runningPrefixedTool', { prefix: label, action })
  }
  return done ? action : t.t('assistant.tool.titleTemplates.runningTool', { action })
}

export const toolTitle = (t: Translator, name: string, rawArgs: string, done: boolean): string => {
  const args = parseArgs(rawArgs)
  const verb = (pending: string, past: string): string =>
    t.t(catalogKey(`assistant.tool.actions.${done ? past : pending}`))
  const target = (action: string, value: string): string =>
    t.t('assistant.tool.titleTemplates.actionTarget', { action, target: value })
  if (name === 'web_extract' || name === 'browser_navigate') {
    const url = firstUrl(args)
    if (url !== '')
      return name === 'web_extract'
        ? target(verb('reading', 'read'), hostname(url))
        : target(verb('opening', 'opened'), hostname(url))
  }
  if (name === 'web_search') {
    const query = firstString(args, ['search_term', 'query'])
    if (query !== '')
      return t.t('assistant.tool.titleTemplates.actionQuoted', {
        action: verb('searching', 'searched'),
        value: compact(query, 48),
      })
  }
  if (name === 'read_file') {
    const path = firstString(args, ['path', 'file', 'filepath'])
    if (path !== '') return target(verb('reading', 'read'), basename(path))
  }
  if (name === 'terminal' || name === 'execute_code') {
    const command = firstString(args, ['command', 'code'])
    if (command !== '') {
      const action = name === 'execute_code' ? verb('runningCode', 'ranCode') : verb('running', 'ran')
      return t.t('assistant.tool.titleTemplates.actionCommand', {
        action,
        command: withoutLeadingAction(compact(summarizeCommand(command), 160), action),
      })
    }
  }
  if (FILE_EDIT_TOOLS.has(name)) {
    const path = firstString(args, ['path', 'file', 'filepath', 'file_path'])
    if (path !== '') return basename(path)
  }
  return generic(t, name, done)
}

const unsuccessful = {
  refused: 'assistant.tool.resultRefused',
  not_run: 'assistant.tool.resultNotRun',
  interrupted: 'assistant.tool.resultInterrupted',
  failed: 'assistant.tool.statusError',
} satisfies Record<Exclude<ToolEnd, 'succeeded'>, MessageKey>

/** A command blocked before execution must never acquire a past-tense "Ran" title. */
export const toolLineTitle = (t: Translator, tool: ToolView): string => {
  const end =
    tool.end ?? (tool.status === 'cancelled' ? 'interrupted' : tool.status === 'error' ? 'failed' : null)
  if (end === null || end === 'succeeded')
    return toolTitle(t, tool.name, tool.arguments, tool.status !== 'running')
  const command = tool.name === 'terminal' ? firstString(parseArgs(tool.arguments), ['command']) : ''
  const target = command ? compact(summarizeCommand(command), 160) : tool.name
  return t.t('assistant.tool.titleTemplates.actionTarget', { action: t.t(unsuccessful[end]), target })
}

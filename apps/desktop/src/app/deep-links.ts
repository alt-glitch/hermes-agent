/** An OS link is untrusted. It can name a page or supply fields for review.
 * It cannot choose a destination, grant consent, or invoke a backend method. */
import { s, type DeepLink } from '@hermes/desktop-ipc'
import type { AddMcp } from '@hermes/wire'

import { parseRoute, type Route } from './routes'

export type ServerDraft = Omit<AddMcp, 'revision' | 'enabled'>
export type PluginDraft = { catalog: string } | { repo: string; ref: string }

export type InstallRequest =
  | { tab: 'plugins'; plugin: PluginDraft }
  | { tab: 'skills'; identifier: string }
  | { tab: 'connectors'; server: ServerDraft }

export interface IncomingInstall {
  readonly id: string
  readonly profile: string
  readonly connection: string
  readonly request: InstallRequest
}

type Action = { route: Route } | InstallRequest | { error: string } | null

// Keep values representable in the existing one-argument/entry-per-line editor.
// Reject invisible controls and bidi overrides rather than reviewing a different value.
const visible = /^[^\p{Cc}\p{Cf}]*$/u
const line = s.string({ pattern: visible })
const argument = s.string({ pattern: /^[^\p{Cc}\p{Cf}]*\S[^\p{Cc}\p{Cf}]*$/u })
const config = s.union(
  s.object({
    type: s.optional(s.literal('stdio')),
    command: argument,
    args: s.optional(s.array(argument)),
    env: s.optional(s.record(line)),
  }),
  s.object({
    type: s.optional(s.literal('http', 'streamable-http', 'sse')),
    url: argument,
    headers: s.optional(s.record(line)),
    oauth: s.optional(s.boolean),
  }),
)

function webUrl(text: string): URL | null {
  if (!/^https?:\/\//.test(text) || /[\s\\]/.test(text)) return null
  try {
    const url = new URL(text)
    return url.hostname && !url.username && !url.password ? url : null
  } catch {
    return null
  }
}

const server = (name: string, encoded: string): ServerDraft | null => {
  if (!/^[A-Za-z0-9._-]{1,64}$/.test(name) || !encoded || encoded.length > 8192) return null
  try {
    const bytes = atob(encoded.replace(/[- ]/g, '+').replace(/_/g, '/'))
    const text = new TextDecoder('utf-8', { fatal: true }).decode(
      Uint8Array.from(bytes, c => c.charCodeAt(0)),
    )
    const result = s.parseJsonText(config, text)
    if (!result.ok) return null
    const value = result.value
    const entries = 'url' in value ? value.headers : value.env
    if (entries && Object.keys(entries).some(key => !/^[a-zA-Z_][a-zA-Z0-9_.-]*$/.test(key))) return null
    if ('url' in value) {
      if (!webUrl(value.url)) return null
      return { name, url: value.url, headers: value.headers ?? {}, oauth: value.oauth ?? false }
    }
    if (value.command.trim() !== value.command) return null
    return { name, command: value.command, args: value.args ?? [], env: value.env ?? {} }
  } catch {
    return null
  }
}

const catalog = (id: string): Action =>
  /^[a-z0-9_-]{1,64}$/.test(id)
    ? { tab: 'plugins', plugin: { catalog: id } }
    : { error: 'Invalid plugin catalog entry.' }

const repository = (source: string, ref: string): Action => {
  if (!ref && /^[a-z0-9_-]{1,64}$/.test(source)) return catalog(source)
  const shorthand = /^[a-zA-Z0-9_-][a-zA-Z0-9_.-]*\/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*$/.test(source)
  const repo = shorthand ? 'https://github.com/' + source : source
  const url = webUrl(repo)
  if (!url || url.protocol !== 'https:' || url.search || url.hash || (ref && !/^[a-fA-F0-9]{40}$/.test(ref)))
    return { error: 'Use an HTTPS plugin repository and a full commit ID if pinned.' }
  return { tab: 'plugins', plugin: { repo, ref } }
}

export function deepLinkAction({ kind, name, params }: DeepLink): Action {
  if (!visible.test(name) || name.includes('\\') || /[?#]/.test(name)) return null
  if (kind === 'open' && name) {
    const route = parseRoute('/' + name)
    if (route.kind === 'page') {
      // Keep ordinary sub-page links. Never pass through an external profile, path or action.
      const query: Record<string, string> = {}
      for (const key of ['tab', 'page', 'pview', 'kview', 'bview']) {
        const value = params[key]
        if (value && /^[a-zA-Z0-9:_-]{1,64}$/.test(value)) query[key] = value
      }
      // The cloud agent to mark in the transfer list (the portal's move-to-cloud link): a name,
      // shown for the user to pick, never acted on.
      const agentKey =
        route.page === 'move-to-cloud' ? 'agent' : route.page === 'settings' ? 'cloudAgent' : null
      const agent = agentKey === null ? undefined : params[agentKey]?.trim()
      if (agentKey !== null && agent && agent.length <= 128 && visible.test(agent)) query[agentKey] = agent
      return { route: { ...route, query } }
    }
    return route.kind === 'session' || route.kind === 'extension' || name === 'new' ? { route } : null
  }
  if (kind === 'connections' && name === 'done')
    return { route: { kind: 'page', page: 'connections', query: {} } }
  if (kind === 'plugin-agent' || kind === 'plugin-desktop' || (kind === 'plugin' && name === 'install')) {
    // A catalog link can never fall back to a supplied repo, even if lookup fails.
    if (params['catalog'] !== undefined) return catalog(params['catalog'].trim())
    return repository(
      params['repo'] || params['identifier'] || (kind === 'plugin' ? '' : name),
      params['ref'] ?? '',
    )
  }
  if (name !== 'install') return null
  if (kind === 'skill') {
    const id = params['identifier'] ?? ''
    const safe = /^(?:[a-zA-Z0-9_@-][a-zA-Z0-9_.@-]*\/)*[a-zA-Z0-9_@-][a-zA-Z0-9_.@-]*$/.test(id)
    const url = webUrl(id)
    return safe || (url && !url.search && !url.hash)
      ? { tab: 'skills', identifier: id }
      : { error: 'Invalid skill identifier.' }
  }
  if (kind === 'mcp') {
    const draft = server(params['name'] ?? '', params['config'] ?? '')
    return draft
      ? { tab: 'connectors', server: draft }
      : { error: 'Invalid MCP link. Supply one HTTP or stdio server configuration.' }
  }
  return null
}

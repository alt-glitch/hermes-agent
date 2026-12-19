/** The native launcher chooses one local root. Discovery reads data only, including
 * when a package was installed by an earlier release or linked from a checkout. */
import { PLUGIN_ID, pluginReviewKey, type Bridge } from '@hermes/desktop-ipc'
import type { WireClient } from '@hermes/wire'

export interface Candidate {
  readonly id: string
  readonly path: string
  readonly source: string
  readonly digest: string
  readonly problem?: string
}

export const slug = PLUGIN_ID
export const reviewKey = pluginReviewKey
export const storageKey = (id: string) => 'hermes.desktop.plugin.values.v1/' + id

export async function readCandidate(bridge: Bridge, id: string, path: string): Promise<Candidate> {
  const failed = (problem: string): Candidate => ({ id, path, source: '', digest: '', problem })
  if (!slug.test(id)) return failed('Use a folder named after the plugin ID.')
  const file = await bridge.invoke('fs.readText', { path })
  if (!file.ok) return failed(file.error.kind === 'missing' ? 'Missing plugin.js' : file.error.message)
  if (file.value.binary) return failed('Expected a UTF-8 JavaScript module.')
  let source = file.value.text
  if (file.value.truncated) {
    const data = await bridge.invoke('fs.readDataUrl', { path })
    if (!data.ok) return failed(data.error.message)
    try {
      const encoded = data.value.dataUrl.split(',')[1] ?? ''
      source = new TextDecoder('utf-8', { fatal: true }).decode(
        Uint8Array.from(atob(encoded), s => s.charCodeAt(0)),
      )
    } catch {
      return failed('Expected a UTF-8 JavaScript module.')
    }
  }
  if (!source.trim()) return failed('Empty plugin.js')
  return { id, path, source, digest: await sha256(source) }
}

const sha256 = async (source: string) => {
  const summary = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(source))
  return [...new Uint8Array(summary)].map(n => n.toString(16).padStart(2, '0')).join('')
}

/** Where an agent plugin's desktop half comes from: the connected Hermes (`plugins.page`), never the disk. */
export const AGENT_PAGE = 'hermes:'
export const isAgentPage = (candidate: Pick<Candidate, 'path'>) => candidate.path.startsWith(AGENT_PAGE)

/** An enabled agent plugin's desktop half (`[[page]] surface = "desktop"`), from the connected Hermes, so a remote
 * one works as a local one does. The digest is taken here, over what the frame will run. */
export async function readPage(client: WireClient, id: string): Promise<Candidate> {
  const path = AGENT_PAGE + id
  try {
    const page = await client.call('plugins.page', { plugin: id })
    if (!page.source.trim()) return { id, path, source: '', digest: '', problem: 'Empty desktop page' }
    return { id, path, source: page.source, digest: await sha256(page.source) }
  } catch (error) {
    return {
      id,
      path,
      source: '',
      digest: '',
      problem: error instanceof Error ? error.message : String(error),
    }
  }
}

/** The connected Hermes' enabled plugins with a desktop page. */
export async function discoverPages(client: WireClient): Promise<readonly Candidate[]> {
  const { plugins } = await client.call('plugins.list')
  return Promise.all(
    plugins
      .filter(row => row.enabled && row.desktop_page && slug.test(row.id))
      .map(row => readPage(client, row.id)),
  )
}

/** One candidate per id: a module in this machine's `desktop-plugins/` (main's copied half of an upgraded home
 * included) wins over the connected Hermes' page of the same plugin. */
export const merged = (disk: readonly Candidate[], pages: readonly Candidate[]): readonly Candidate[] => {
  const local = new Set(disk.map(row => row.id))
  return [...disk, ...pages.filter(row => !local.has(row.id))]
}

export async function discover(bridge: Bridge): Promise<readonly Candidate[]> {
  const root = bridge.boot.desktopPlugins
  if (!root) return []
  const files = await bridge.invoke('fs.list', { path: root })
  if (!files.ok) {
    if (files.error.kind === 'missing') return []
    throw new Error(files.error.message)
  }
  const sep = bridge.boot.platform === 'win32' ? '\\' : '/'
  return Promise.all(
    files.value
      .filter(row => row.kind === 'directory' && !row.name.startsWith('.'))
      .map(row => readCandidate(bridge, row.name, root + sep + row.name + sep + 'plugin.js')),
  )
}

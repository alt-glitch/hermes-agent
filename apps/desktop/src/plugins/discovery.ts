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
  /** The tools of the agent plugin of this id, as the connected Hermes lists them: whose `tool.complete` the
   * frame hears (`ctx.onEvent`). */
  readonly tools?: readonly string[]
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
export async function readPage(
  client: WireClient,
  id: string,
  tools?: readonly string[],
): Promise<Candidate> {
  const path = AGENT_PAGE + id
  try {
    const page = await client.call('plugins.page', { plugin: id })
    if (!page.source.trim())
      return hearing({ id, path, source: '', digest: '', problem: 'Empty desktop page' }, tools)
    return hearing({ id, path, source: page.source, digest: await sha256(page.source) }, tools)
  } catch (error) {
    const problem = error instanceof Error ? error.message : String(error)
    return hearing({ id, path, source: '', digest: '', problem }, tools)
  }
}

/** *row* hearing *tools* (`Candidate.tools`) when the connected Hermes listed any for its plugin. */
const hearing = (row: Candidate, tools: readonly string[] | undefined): Candidate =>
  tools ? { ...row, tools } : row

/** What the connected Hermes offers the desktop plugins: its enabled plugins' desktop pages, and every enabled
 * plugin's tools by id (a copied desktop half of an upgraded home hears its plugin's tools too). */
export interface Connected {
  readonly pages: readonly Candidate[]
  readonly tools: ReadonlyMap<string, readonly string[]>
}

export async function connectedPlugins(client: WireClient): Promise<Connected> {
  const { plugins } = await client.call('plugins.list')
  const enabled = plugins.filter(row => row.enabled && slug.test(row.id))
  const tools = new Map(enabled.map(row => [row.id, row.tools] as const))
  const pages = await Promise.all(
    enabled.filter(row => row.desktop_page).map(row => readPage(client, row.id, row.tools)),
  )
  return { pages, tools }
}

/** The connected Hermes' enabled plugins with a desktop page. */
export const discoverPages = async (client: WireClient): Promise<readonly Candidate[]> =>
  (await connectedPlugins(client)).pages

/** One candidate per id: a module in this machine's `desktop-plugins/` (main's copied half of an upgraded home
 * included) wins over the connected Hermes' page of the same plugin, and hears that plugin's tools. */
export const merged = (
  disk: readonly Candidate[],
  pages: readonly Candidate[],
  tools: ReadonlyMap<string, readonly string[]> = new Map(),
): readonly Candidate[] => {
  const local = new Set(disk.map(row => row.id))
  const own: Candidate[] = []
  for (const row of disk) own.push(hearing(row, tools.get(row.id)))
  return [...own, ...pages.filter(row => !local.has(row.id))]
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

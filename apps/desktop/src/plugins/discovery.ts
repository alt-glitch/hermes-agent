/** The native launcher chooses one local root. Discovery reads data only, including
 * when a package was installed by an earlier release or linked from a checkout. */
import type { Bridge } from '@hermes/desktop-ipc'

export interface Candidate {
  readonly id: string
  readonly path: string
  readonly source: string
  readonly digest: string
  readonly problem?: string
}

export const slug = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/

export const reviewKey = (id: string) => 'hermes.desktop.plugin.approved.v1/' + id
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
  const summary = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(source))
  const digest = [...new Uint8Array(summary)].map(n => n.toString(16).padStart(2, '0')).join('')
  return { id, path, source, digest }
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

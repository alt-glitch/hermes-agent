/** A system browser cannot use Electron's blob URLs. Give it a private file
 * containing a sandboxed srcdoc. Only this module creates the path to open. */
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { PREVIEW_POLICY, previewDocument } from '@hermes/desktop-ipc'

function wrapper(html: string): string {
  const frame = previewDocument(html)
    .replaceAll('&', '&amp;')
    .replaceAll('"', '&quot;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
  // The frame inherits the outer policy too. Its own more restrictive
  // policy forbids further frames and loading resources off this machine.
  const policy = PREVIEW_POLICY + '; frame-src about:'
  return `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${policy}">
<title>Hermes</title><style>iframe{position:fixed;inset:0;width:100%;height:100%;border:0}</style>
<iframe sandbox="allow-scripts" referrerpolicy="no-referrer" srcdoc="${frame}"></iframe>`
}

export class BrowserPreviews {
  readonly #root: string
  readonly #launch: (url: string) => Promise<void>
  readonly #folders = new Set<string>()
  #closed = false

  constructor(root: string, launch: (url: string) => Promise<void>) {
    this.#root = root
    this.#launch = launch
  }

  async open(html: string): Promise<void> {
    if (this.#closed) throw new Error('Desktop is closing.')
    const folder = await mkdtemp(join(this.#root, 'hermes-preview-'))
    const file = join(folder, 'index.html')
    try {
      await writeFile(file, wrapper(html), { flag: 'wx', mode: 0o600 })
      if (this.#closed) return
      await this.#launch(pathToFileURL(file).href)
      if (!this.#closed) this.#folders.add(folder)
    } finally {
      if (!this.#folders.has(folder)) await rm(folder, { recursive: true, force: true })
    }
  }

  async close(): Promise<void> {
    this.#closed = true
    await Promise.all(Array.from(this.#folders, folder => rm(folder, { recursive: true, force: true })))
    this.#folders.clear()
  }
}

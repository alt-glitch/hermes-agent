/** The PDF viewer's one-shot input. A trusted page submits bytes, never a
 * file path or a URL. The userData session has no generic PDF reader. */
import { randomUUID } from 'node:crypto'

interface Frame {
  readonly frameTreeNodeId: number
  readonly name: string
  readonly url: string
  readonly parent: Frame | null
}

interface Navigation {
  readonly isMainFrame: boolean
  readonly frame: Frame | null
  readonly initiator?: Frame | null
  readonly url: string
}

const VIEWER = 'chrome-extension://mhjfbmdgcfjbbpaeojofohoefgiehjai/'
const STREAM = /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/
const PREFIX = 'hermes-media://pdf/'
const DATA = 'data:application/pdf;base64,'
const LIMIT = 16 * 1024 * 1024

interface Pending {
  owner: number
  name: string
  state: 'ready' | 'loading' | 'served'
  frame?: number
  bytes: Buffer | null
  expires: ReturnType<typeof setTimeout>
}

export class PdfPreviews {
  readonly #pending = new Map<string, Pending>()
  #generation = 0

  prepare(owner: number, dataUrl: string) {
    if (
      dataUrl.length > DATA.length + 4 * Math.ceil(LIMIT / 3) ||
      !dataUrl.startsWith(DATA) ||
      this.#pending.size >= 32
    )
      return null
    const encoded = dataUrl.slice(DATA.length)
    const bytes = Buffer.from(encoded, 'base64')
    if (
      bytes.length > LIMIT ||
      bytes.toString('base64') !== encoded ||
      !bytes.subarray(0, 5).equals(Buffer.from('%PDF-'))
    )
      return null
    let total = bytes.length
    for (const entry of this.#pending.values()) total += entry.bytes?.length ?? 0
    if (total > 4 * LIMIT) return null
    const url = PREFIX + randomUUID() + '/document.pdf'
    const name = 'hermes-pdf-' + randomUUID()
    const expires = setTimeout(() => this.release(owner, url), 15000)
    expires.unref()
    this.#pending.set(url, { owner, name, bytes, expires, state: 'ready' })
    return { url, name }
  }

  release(owner: number, url: string) {
    const entry = this.#pending.get(url)
    if (entry?.owner !== owner) return
    clearTimeout(entry.expires)
    this.#pending.delete(url)
  }

  forget(owner: number) {
    for (const [url, entry] of this.#pending) if (entry.owner === owner) this.release(owner, url)
  }

  generation(next: number) {
    if (this.#generation === next) return
    this.#generation = next
    for (const [url, entry] of this.#pending) this.release(entry.owner, url)
  }

  /** The top page loads its named child once. Chromium then loads one
   * extension-owned stream beneath that exact PDF, never a web resource. */
  allow(owner: number, top: Frame, { url, frame, initiator, isMainFrame }: Navigation): boolean {
    if (isMainFrame || !frame || !initiator || frame.parent !== initiator) return false
    if (initiator === top) {
      const entry = this.#pending.get(url)
      if (!entry || entry.owner !== owner || entry.state !== 'ready' || entry.name !== frame.name)
        return false
      entry.state = 'loading'
      entry.frame = frame.frameTreeNodeId
      return true
    }
    const pdf = initiator.parent
    if (
      !pdf ||
      pdf.parent !== top ||
      initiator.url !== VIEWER + 'index.html' ||
      !url.startsWith(VIEWER) ||
      !STREAM.test(url.slice(VIEWER.length))
    )
      return false
    const entry = this.#pending.get(pdf.url)
    if (
      !entry ||
      entry.owner !== owner ||
      entry.state !== 'served' ||
      entry.name !== pdf.name ||
      entry.frame !== pdf.frameTreeNodeId
    )
      return false
    this.release(owner, pdf.url)
    return true
  }

  serve(request: Request): Response | null {
    if (!request.url.startsWith(PREFIX)) return null
    const entry = this.#pending.get(request.url)
    if (!entry || entry.state !== 'loading' || !entry.bytes || request.method !== 'GET')
      return new Response(null, { status: 404 })
    const bytes = entry.bytes
    entry.bytes = null
    entry.state = 'served'
    return new Response(new Uint8Array(bytes), {
      headers: {
        'Content-Type': 'application/pdf',
        'Content-Length': String(bytes.length),
        'Cache-Control': 'no-store',
        'X-Content-Type-Options': 'nosniff',
        'Referrer-Policy': 'no-referrer',
      },
    })
  }
}

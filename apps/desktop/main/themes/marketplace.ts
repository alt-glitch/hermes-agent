/** Main owns Marketplace requests. Neither renderer input nor redirects can select arbitrary hosts. */
import { s, type MarketplaceTheme, type MarketplaceEntry } from '@hermes/desktop-ipc'
import { ARCHIVE_LIMIT } from './archive.ts'
import { themeColors } from './colors.ts'

const GALLERY = 'https://marketplace.visualstudio.com/_apis/public/gallery/extensionquery'
const text = (value: unknown) => (typeof value === 'string' ? value.trim() : '')
const records = (value: unknown) => (Array.isArray(value) ? value.filter(s.isRecord) : [])

type RequestTheme = (url: URL, init: RequestInit) => Promise<Response>

const download = async (
  request: RequestTheme,
  url: URL,
  signal: AbortSignal,
  body?: string,
  redirects = 0,
): Promise<Buffer> => {
  const host = url.hostname
  if (
    url.protocol !== 'https:' ||
    url.port ||
    url.username ||
    url.password ||
    !(
      host === 'marketplace.visualstudio.com' ||
      host.endsWith('.gallerycdn.vsassets.io') ||
      host.endsWith('.gallery.vsassets.io')
    )
  )
    throw new Error('Unexpected Marketplace download address.')
  signal.throwIfAborted()
  const response = await request(url, {
    signal,
    redirect: 'manual',
    ...(body
      ? {
          method: 'POST',
          headers: {
            Accept: 'application/json;api-version=3.0-preview.1',
            'Content-Type': 'application/json',
            'User-Agent': 'Hermes-Desktop',
          },
          body,
        }
      : {}),
  })
  if (!response.ok || !response.body) {
    await response.body?.cancel()
    const next = response.headers.get('location')
    if (!body && next && response.status >= 300 && response.status < 400 && redirects < 5)
      return download(request, new URL(next, url), signal, undefined, redirects + 1)
    throw new Error('Marketplace request failed (' + response.status + ').')
  }
  const cap = body ? 4 * 1024 * 1024 : ARCHIVE_LIMIT
  const chunks: Uint8Array[] = []
  let length = 0
  for await (const chunk of response.body) {
    if (!(chunk instanceof Uint8Array)) throw new Error('Invalid Marketplace response.')
    length += chunk.length
    if (length > cap) throw new Error('Marketplace response is too large.')
    chunks.push(chunk)
  }
  return Buffer.concat(chunks, length)
}

const extensions = async (request: RequestTheme, signal: AbortSignal, query: string, exact: boolean) => {
  const criteria = exact
    ? [{ filterType: 7, value: query }]
    : [
        { filterType: 8, value: 'Microsoft.VisualStudio.Code' },
        { filterType: 5, value: 'Themes' },
        { filterType: 12, value: '4096' },
        ...(query ? [{ filterType: 10, value: query }] : []),
      ]
  const body = JSON.stringify({
    filters: [{ criteria, pageNumber: 1, pageSize: exact ? 1 : 40, sortBy: 4, sortOrder: 0 }],
    flags: exact ? 914 : 772,
  })
  const raw = await download(request, new URL(GALLERY), signal, body)
  const parsed = s.parseJsonText(s.unknown, raw.toString('utf8'))
  const first = parsed.ok && s.isRecord(parsed.value) && records(parsed.value['results'])[0]
  if (!first || !Array.isArray(first['extensions'])) throw new Error('Invalid Marketplace response.')
  return records(first['extensions'])
}

const entry = (item: s.JsonRecord): MarketplaceEntry | null => {
  const publisher = item['publisher']
  const id =
    (s.isRecord(publisher) ? text(publisher['publisherName']) : '') + '.' + text(item['extensionName'])
  if (!/^[\w-]+\.[\w-]+$/.test(id) || id.length > 256) return null
  const label =
    text(item['displayName'])
      .replace(/[\p{Cc}\p{Bidi_Control}]/gu, '')
      .trim() || id
  return { id, label: label.slice(0, 180) }
}

export class ThemeMarketplace {
  readonly #closed = new AbortController()
  readonly #searches = new Map<number, AbortController>()
  #installing = false
  readonly #request: RequestTheme
  constructor(request: RequestTheme = fetch) {
    this.#request = request
  }

  close() {
    this.#closed.abort()
  }

  async search(query: string, windowId: number): Promise<MarketplaceEntry[]> {
    this.#searches.get(windowId)?.abort()
    const pending = new AbortController()
    this.#searches.set(windowId, pending)
    try {
      const signal = AbortSignal.any([this.#closed.signal, pending.signal, AbortSignal.timeout(20000)])
      const list = await extensions(this.#request, signal, query.trim(), false)
      const results = new Map<string, MarketplaceEntry>()
      for (const item of list) {
        const candidate = entry(item)
        if (!candidate) continue
        const tags = item['tags']
        if (
          Array.isArray(tags) &&
          tags.some(tag => ['icon-theme', 'product-icon-theme'].includes(text(tag).toLowerCase()))
        )
          continue
        if (
          /\b(icon theme|file icons?|product icons?|icon pack|fileicons)\b/i.test(
            candidate.label + ' ' + text(item['shortDescription']),
          )
        )
          continue
        results.set(candidate.id, candidate)
        if (results.size >= 20) break
      }
      return [...results.values()]
    } finally {
      if (this.#searches.get(windowId) === pending) this.#searches.delete(windowId)
    }
  }

  async fetchTheme(id: string): Promise<MarketplaceTheme> {
    if (this.#installing) throw new Error('Another theme is being downloaded.')
    this.#installing = true
    try {
      const signal = AbortSignal.any([this.#closed.signal, AbortSignal.timeout(20000)])
      const [item] = await extensions(this.#request, signal, id, true)
      const candidate = item && entry(item)
      if (!item || !candidate || candidate.id.toLowerCase() !== id.toLowerCase())
        throw new Error('Marketplace extension not found.')
      const version = records(item['versions'])[0]
      const archive = records(version?.['files']).find(
        file => file['assetType'] === 'Microsoft.VisualStudio.Services.VSIXPackage',
      )
      if (!archive) throw new Error('No package for this theme.')
      const bytes = await download(this.#request, new URL(text(archive['source'])), signal)
      return { ...candidate, ...(await themeColors(bytes, signal)) }
    } finally {
      this.#installing = false
    }
  }
}

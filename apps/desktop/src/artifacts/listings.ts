/** A listing is authored in a fenced JSON block. Its page and gallery are
 * never scraped or framed. Every displayed field is treated as plain text. */
export interface Listing {
  readonly address: string
  readonly price: string
  readonly note: string
  readonly details: readonly string[]
  readonly catches: readonly string[]
  readonly images: readonly string[]
  readonly links: readonly { readonly url: string; readonly label: string }[]
}

const text = (value: unknown) => (typeof value === 'string' ? value.trim().slice(0, 400) : '')
const list = (value: unknown): readonly unknown[] => (Array.isArray(value) ? value : [value])
const words = (value: unknown) => list(value).map(text).filter(Boolean).slice(0, 12)

const record = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value)

const amount = (value: unknown, unit: string) => {
  const n = typeof value === 'number' ? value : Number(text(value))
  return n > 0 && n <= 99 ? Math.round(n * 10) / 10 + ' ' + unit : ''
}

const links = (value: unknown, limit: number) => {
  const entries = new Map<string, string>()
  for (const part of list(value)) {
    const raw = text(record(part) ? part['url'] : part)
    if (!/^https?:\/\//i.test(raw)) continue
    const url = URL.parse(raw)
    if (!url || url.username || url.password || entries.has(url.href)) continue
    const name = record(part) ? text(part['label']) : ''
    entries.set(url.href, name || url.hostname.replace(/^www\./, ''))
    if (entries.size === limit) break
  }
  return Array.from(entries, ([url, label]) => ({ url, label }))
}

export const parseListings = (code: string): readonly Listing[] => {
  let raw: unknown
  try {
    raw = JSON.parse(code)
  } catch {
    return []
  }
  const entries = record(raw) && Array.isArray(raw['listings']) ? raw['listings'] : list(raw)
  const cards: Listing[] = []
  for (const data of entries.slice(0, 24)) {
    if (!record(data)) continue
    const address = text(data['address']) || text(data['title'])
    if (!address) continue
    cards.push({
      address,
      price: text(data['price']),
      note: text(data['note']) || text(data['why']),
      details: [
        amount(data['beds'], 'bd'),
        amount(data['baths'], 'ba'),
        text(data['size']) || text(data['sqft']),
        ...words(data['facts']),
      ].filter(Boolean),
      catches: words(data['catches']),
      links: links(data['links'] ?? data['url'], 12),
      images: links(data['images'] ?? data['image'], 40).map(entry => entry.url),
    })
  }
  return cards
}

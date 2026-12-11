// Ids are brands (`SessionId`, `RequestId`, ...): a plain string becomes one only through `isId`,
// which checks it. The server mints most ids; a client mints request and session ids, and reads ids
// a person typed (`/resume <id>`), and both go through the same check.

import type { BrandName, Brands } from './contract'

/** What any id may hold: 1 to 256 characters, none of them whitespace or a control character. */
const ID = /^[^\s\p{Cc}]{1,256}$/u

/** The one guard that makes an id of any brand. */
export function isId<B extends BrandName>(_brand: B, text: string): text is Brands[B] {
  return ID.test(text)
}

/** `text` (trimmed) as an id of `brand`, or null when it cannot be one. */
export function parseId<B extends BrandName>(brand: B, text: string): Brands[B] | null {
  const trimmed = text.trim()
  return isId(brand, trimmed) ? trimmed : null
}

function mint<B extends BrandName>(brand: B, text: string): Brands[B] {
  if (isId(brand, text)) return text
  throw new Error(`minted an invalid ${brand}: ${JSON.stringify(text)}`)
}

/** A fresh request id for a user action (Enter, branch, run command). Journal it before sending. */
export function newRequestId(): Brands['RequestId'] {
  return mint('RequestId', crypto.randomUUID())
}

const pad = (n: number): string => String(n).padStart(2, '0')

/** A fresh id for a conversation the user is starting: `YYYYMMDD_HHMMSS_<12 hex>`, as the server's. */
export function newSessionId(now = new Date()): Brands['SessionId'] {
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`
  return mint('SessionId', `${stamp}_${crypto.randomUUID().replaceAll('-', '').slice(0, 12)}`)
}

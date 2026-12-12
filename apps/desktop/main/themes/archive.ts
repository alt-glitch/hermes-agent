/** Read only contributed color data from a VSIX. No installation, filesystem writes or code loading. */
import { s } from '@hermes/desktop-ipc'
import { promisify } from 'node:util'
import { crc32, inflateRaw } from 'node:zlib'

const inflate = promisify(inflateRaw)
const MIB = 1024 * 1024
export const ARCHIVE_LIMIT = 40 * MIB
const ENTRY_LIMIT = 16 * MIB
const TOTAL_LIMIT = 64 * MIB

interface Entry {
  readonly method: number
  readonly offset: number
  readonly compressed: number
  readonly size: number
  readonly checksum: number
}

const requireZip = (valid: boolean) => {
  if (!valid) throw new Error('Invalid or unsupported VSIX archive.')
}

/** Central directory sizes also cover entries that use trailing data descriptors. */
const directory = (zip: Buffer) => {
  requireZip(zip.length <= ARCHIVE_LIMIT && zip.length >= 22)
  let end = zip.length - 22
  const floor = Math.max(0, end - 65535)
  while (
    end >= floor &&
    (zip.readUInt32LE(end) !== 0x06054b50 || end + 22 + zip.readUInt16LE(end + 20) !== zip.length)
  )
    end--
  requireZip(end >= floor && zip.readUInt32LE(end + 4) === 0)
  const records = zip.readUInt16LE(end + 10)
  const start = zip.readUInt32LE(end + 16)
  requireZip(
    records <= 16384 && records === zip.readUInt16LE(end + 8) && start + zip.readUInt32LE(end + 12) === end,
  )
  const files = new Map<string, Entry>()
  let pos = start
  for (let i = 0; i < records; i++) {
    requireZip(pos + 46 <= end && zip.readUInt32LE(pos) === 0x02014b50)
    const length = zip.readUInt16LE(pos + 28)
    const next = pos + 46 + length + zip.readUInt16LE(pos + 30) + zip.readUInt16LE(pos + 32)
    requireZip(next <= end && !(zip.readUInt16LE(pos + 8) & 1))
    const name = zip.toString('utf8', pos + 46, pos + 46 + length)
    if (name.startsWith('extension/') && /\.jsonc?$/i.test(name)) {
      requireZip(!files.has(name))
      files.set(name, {
        method: zip.readUInt16LE(pos + 10),
        offset: zip.readUInt32LE(pos + 42),
        compressed: zip.readUInt32LE(pos + 20),
        size: zip.readUInt32LE(pos + 24),
        checksum: zip.readUInt32LE(pos + 16),
      })
    }
    pos = next
  }
  requireZip(pos === end)
  return { files, start }
}

const read = async (zip: Buffer, entry: Entry, name: string, start: number, limit: number) => {
  const { offset, method, compressed, size, checksum } = entry
  requireZip(offset + 30 <= start && zip.readUInt32LE(offset) === 0x04034b50)
  const length = zip.readUInt16LE(offset + 26)
  const data = offset + 30 + length + zip.readUInt16LE(offset + 28)
  requireZip(
    size > 0 &&
      size <= limit &&
      data + compressed <= start &&
      zip.readUInt16LE(offset + 8) === method &&
      (method === 0 || method === 8) &&
      !(zip.readUInt16LE(offset + 6) & 1) &&
      zip.toString('utf8', offset + 30, offset + 30 + length) === name,
  )
  const payload = zip.subarray(data, data + compressed)
  const raw = method === 8 ? await inflate(payload, { maxOutputLength: size }) : payload
  requireZip(raw.length === size && crc32(raw) === checksum)
  return raw.toString('utf8')
}

/** Count failed inflations against the budget too. Repeated contributions read a file once. */
export async function* themeFiles(zip: Buffer, signal: AbortSignal) {
  const { files, start } = directory(zip)
  const key = 'extension/package.json'
  const manifest = files.get(key)
  if (!manifest) throw new Error('Missing extension manifest.')
  const parsed = s.parseJsonText(s.unknown, await read(zip, manifest, key, start, ENTRY_LIMIT))
  const contributions = parsed.ok && s.isRecord(parsed.value) && parsed.value['contributes']
  const themes = s.isRecord(contributions) && contributions['themes']
  if (!Array.isArray(themes)) return
  let remaining = TOTAL_LIMIT - manifest.size
  let attempts = 0
  for (const item of themes) {
    signal.throwIfAborted()
    if (attempts >= 64 || remaining <= 0) break
    const path = s.isRecord(item) && item['path']
    if (typeof path !== 'string') continue
    const name = 'extension/' + path.replace(/^\.\//, '')
    const entry = files.get(name)
    if (!entry || name.includes('\\') || name.split('/').includes('..')) continue
    files.delete(name)
    const limit = Math.min(remaining, ENTRY_LIMIT)
    attempts++
    // A generator reads one file at a time. Done once we have light and dark.
    remaining -= limit
    yield read(zip, entry, name, start, limit).then(
      source => {
        remaining += limit - entry.size
        return source
      },
      () => null,
    )
  }
}

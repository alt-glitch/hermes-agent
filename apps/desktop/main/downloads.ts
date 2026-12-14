/** One explicit export per window. No renderer path names a destination.
 * A changed gateway, closed document or incomplete read cannot publish it. */
import type { ParamsOf, PayloadOf } from '@hermes/desktop-ipc'
import { constants, open, stat, type FileHandle } from 'node:fs/promises'
import { basename } from 'node:path'
import { saveExport } from './files.ts'
import { resolvePath } from './workspace/paths.ts'

const BLOCK = 1 << 20
const LIMIT = 256 * BLOCK
type Part = ParamsOf<'file.part'>
type Chunk = Extract<Part, { readonly data: string }>
interface Active {
  id: string
  stop: AbortController
  receive: ((chunk: Chunk) => void) | null
}

export function suggestedName(name: string) {
  const file = basename(name.replaceAll('\\', '/'))
    .replace(/[<>:"|?*]/g, '_')
    .trim()
    .replace(/[. ]+$/u, '')
  return !file ||
    file.length > 200 ||
    /^(con|prn|aux|nul|lpt\d|com\d)(\.|$)/i.test(file) ||
    [...file].some(c => c.charCodeAt(0) < 32)
    ? 'download'
    : file
}

async function copyDevice(input: string, home: string, target: FileHandle, signal: AbortSignal) {
  if (input.replaceAll('\\', '/').startsWith('//')) throw new Error('A local file is required.')
  const { path } = await resolvePath(input, home)
  const before = await stat(path, { bigint: true })
  if (!before.isFile() || before.size > LIMIT)
    throw new Error('Choose a regular file no larger than 256 MiB.')
  const verify = (info: typeof before) => {
    if (
      info.dev !== before.dev ||
      info.ino !== before.ino ||
      info.size !== before.size ||
      info.mtimeNs !== before.mtimeNs ||
      info.ctimeNs !== before.ctimeNs
    )
      throw new Error('The file changed during download.')
  }
  signal.throwIfAborted()
  const source = await open(path, constants.O_RDONLY | constants.O_NONBLOCK | (constants.O_NOFOLLOW ?? 0))
  try {
    verify(await source.stat({ bigint: true }))
    const block = Buffer.alloc(Math.min(BLOCK, Number(before.size)))
    // One reusable buffer bounds memory, and each block is published before the next is read.
    const copy = async (remaining: number): Promise<void> => {
      if (remaining <= 0) return
      signal.throwIfAborted()
      const { bytesRead } = await source.read(block, 0, Math.min(block.length, remaining))
      if (!bytesRead) throw new Error('The file ended early.')
      await target.writeFile(block.subarray(0, bytesRead))
      return copy(remaining - bytesRead)
    }
    await copy(Number(before.size))
    verify(await source.stat({ bigint: true }))
    verify(await stat(path, { bigint: true }))
  } finally {
    await source.close()
  }
}

async function requestPart(active: Active, signal: AbortSignal, request: () => void) {
  const waiting = AbortSignal.any([signal, AbortSignal.timeout(30000)])
  waiting.throwIfAborted()
  const reply = Promise.withResolvers<Chunk>()
  const abort = () => reply.reject(waiting.reason)
  waiting.addEventListener('abort', abort, { once: true })
  active.receive = reply.resolve
  try {
    request()
    return await reply.promise
  } finally {
    waiting.removeEventListener('abort', abort)
    active.receive = null
  }
}

async function copyRemote(
  active: Active,
  file: FileHandle,
  request: (message: PayloadOf<'file.next'>) => void,
  signal: AbortSignal,
) {
  // The next block depends on this response, and is asked for only after this one is written
  // (backpressure).
  const next = async (offset: number, known: number | undefined): Promise<void> => {
    const part = await requestPart(active, signal, () => request({ id: active.id, offset }))
    const size = known ?? part.size
    const bytes = Buffer.from(part.data, 'base64')
    if (
      size > LIMIT ||
      part.offset !== offset ||
      part.size !== size ||
      bytes.length !== Math.min(BLOCK, size - offset) ||
      bytes.toString('base64') !== part.data
    )
      throw new Error('Invalid or incomplete download.')
    signal.throwIfAborted()
    await file.writeFile(bytes)
    if (offset + bytes.length < size) return next(offset + bytes.length, size)
  }
  await next(0, undefined)
}

export class Downloads {
  readonly #active = new Map<number, Active>()

  receive(owner: number, part: Part) {
    const active = this.#active.get(owner)
    if (!active || active.id !== part.id) return
    if ('error' in part) active.stop.abort(new Error(part.error))
    else active.receive?.(part)
  }

  async save(
    owner: number,
    item: ParamsOf<'file.save'>,
    deps: {
      home: string
      signal: AbortSignal
      choose: (name: string) => Promise<string | null>
      request: (message: PayloadOf<'file.next'>) => void
    },
  ): Promise<boolean> {
    if (this.#active.has(owner)) throw new Error('A download is already in progress.')
    const active: Active = { id: item.id, stop: new AbortController(), receive: null }
    this.#active.set(owner, active)
    try {
      const signal = AbortSignal.any([deps.signal, active.stop.signal])
      signal.throwIfAborted()
      const target = await deps.choose(suggestedName(item.name))
      if (!target) return false
      await saveExport(
        target,
        file =>
          item.path !== null
            ? copyDevice(item.path, deps.home, file, signal)
            : copyRemote(active, file, deps.request, signal),
        signal,
      )
      return true
    } finally {
      this.#active.delete(owner)
    }
  }
}

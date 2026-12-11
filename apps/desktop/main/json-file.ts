/**
 * One small JSON file in the user-data dir, read once and then owned by this process.
 *
 * Every change is a read-modify-write through `update(fn)`, run one at a time in call order, so
 * two concurrent changes can never overwrite each other. Writes go to a temporary file that is
 * renamed over the old one, so a crash leaves the old or the new file, never half of one. Keys
 * this build does not know are kept as they were, so an older or newer build's data survives.
 */

import { readFileSync } from 'node:fs'
import { mkdir, rename, writeFile } from 'node:fs/promises'
import { dirname } from 'node:path'

export type Raw = Readonly<Record<string, unknown>>

export interface Codec<T> {
  /** Reads the typed value from whatever the file held; garbage becomes the default. */
  readonly decode: (raw: Raw) => T
  /** The keys to write for `value`, merged over the keys already in the file; `undefined` removes one. */
  readonly encode: (value: T) => Raw
}

const readRaw = (path: string): Raw => {
  try {
    const parsed: unknown = JSON.parse(readFileSync(path, 'utf8'))
    return typeof parsed === 'object' && parsed !== null && !Array.isArray(parsed) ? (parsed as Raw) : {}
  } catch {
    return {}
  }
}

export class JsonFile<T> {
  readonly path: string
  readonly #codec: Codec<T>
  #raw: Raw = {}
  #value: T | undefined
  #loaded = false
  #queue: Promise<unknown> = Promise.resolve()
  #writes = 0

  constructor(path: string, codec: Codec<T>) {
    this.path = path
    this.#codec = codec
  }

  get(): T {
    if (!this.#loaded) {
      this.#raw = readRaw(this.path)
      this.#value = this.#codec.decode(this.#raw)
      this.#loaded = true
    }
    return this.#value as T
  }

  /** Applies `change` to the latest value and persists it; resolves with what was written. */
  update(change: (current: T) => T): Promise<T> {
    const run = this.#queue.then(async () => {
      const current = this.get()
      const next = change(current)
      if (Object.is(next, current)) return current
      const raw = { ...this.#raw, ...this.#codec.encode(next) }
      await mkdir(dirname(this.path), { recursive: true })
      const temporary = `${this.path}.${process.pid}.${(this.#writes += 1)}.tmp`
      await writeFile(temporary, `${JSON.stringify(raw, null, 2)}\n`, 'utf8')
      await rename(temporary, this.path)
      this.#raw = raw
      this.#value = next
      return next
    })
    // A failed write must not wedge every later one behind it.
    this.#queue = run.catch(() => undefined)
    return run
  }
}

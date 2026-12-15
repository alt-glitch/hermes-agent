/**
 * `HERMES_HOME/logs/desktop.log`: one line per event, stamped like Python's `asctime` so every
 * file in `logs/` reads on one clock and `hermes logs desktop --since` can parse it. Rotated at
 * 10 MB with three backups, so a boot loop cannot fill the disk.
 */

import { appendFileSync, mkdirSync, renameSync, rmSync, statSync } from 'node:fs'
import { dirname } from 'node:path'

export type Level = 'debug' | 'info' | 'warn' | 'error'

/** What a log line can carry after its message, written as JSON. */
export type LogValue = string | number | boolean | null | undefined | readonly LogValue[]
export type LogFields = { readonly [key: string]: LogValue }

export interface Logger {
  debug(scope: string, message: string, fields?: LogFields): void
  info(scope: string, message: string, fields?: LogFields): void
  warn(scope: string, message: string, fields?: LogFields): void
  error(scope: string, message: string, fields?: LogFields): void
  flush(): void
}

const MAX_BYTES = 10 * 1024 * 1024
const BACKUPS = 3
const FLUSH_MS = 120
/** Lines kept in memory for `recent()` (main's `hermesLog`, 300). */
const KEPT = 300

const pad = (value: number, width = 2): string => String(value).padStart(width, '0')

/** `2026-09-28 13:18:46,062` in local time. */
export function stamp(date: Date): string {
  const day = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
  const time = `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
  return `${day} ${time},${pad(date.getMilliseconds(), 3)}`
}

export function formatLine(
  date: Date,
  level: Level,
  scope: string,
  message: string,
  fields?: LogFields,
): string {
  const extra = fields === undefined || Object.keys(fields).length === 0 ? '' : ` ${JSON.stringify(fields)}`
  const tag = level === 'info' ? '' : ` ${level.toUpperCase()}`
  return `${stamp(date)} [hermes]${tag} ${scope}: ${message}${extra}`.replaceAll('\n', '\\n')
}

/** Writes are batched and flushed on a short timer, and synchronously on `flush()` at exit. */
export class FileLogger implements Logger {
  readonly #path: string
  readonly #echo: boolean
  #pending: string[] = []
  #recent: string[] = []
  #timer: ReturnType<typeof setTimeout> | null = null

  constructor(path: string, options: { echo?: boolean } = {}) {
    this.#path = path
    this.#echo = options.echo ?? false
  }

  debug(scope: string, message: string, fields?: LogFields): void {
    this.#write('debug', scope, message, fields)
  }
  info(scope: string, message: string, fields?: LogFields): void {
    this.#write('info', scope, message, fields)
  }
  warn(scope: string, message: string, fields?: LogFields): void {
    this.#write('warn', scope, message, fields)
  }
  error(scope: string, message: string, fields?: LogFields): void {
    this.#write('error', scope, message, fields)
  }

  /** The newest lines written, oldest first (at most 300): a failure screen shows them. */
  recent(): readonly string[] {
    return this.#recent
  }

  flush(): void {
    if (this.#timer !== null) clearTimeout(this.#timer)
    this.#timer = null
    if (this.#pending.length === 0) return
    const text = `${this.#pending.join('\n')}\n`
    this.#pending = []
    try {
      mkdirSync(dirname(this.#path), { recursive: true })
      this.#rotateIfFull()
      appendFileSync(this.#path, text)
    } catch {
      // A log that cannot be written must never take the app down with it.
    }
  }

  #write(level: Level, scope: string, message: string, fields?: LogFields): void {
    const line = formatLine(new Date(), level, scope, message, fields)
    if (this.#echo) process.stderr.write(`${line}\n`)
    this.#pending.push(line)
    this.#recent = [...this.#recent.slice(this.#recent.length >= KEPT ? 1 : 0), line]
    this.#timer ??= setTimeout(() => this.flush(), FLUSH_MS)
  }

  #rotateIfFull(): void {
    let size: number
    try {
      size = statSync(this.#path).size
    } catch {
      return
    }
    if (size < MAX_BYTES) return
    rmSync(`${this.#path}.${BACKUPS}`, { force: true })
    for (let n = BACKUPS - 1; n >= 1; n -= 1) {
      try {
        renameSync(`${this.#path}.${n}`, `${this.#path}.${n + 1}`)
      } catch {
        // That backup does not exist yet.
      }
    }
    renameSync(this.#path, `${this.#path}.1`)
  }
}

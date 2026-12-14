/**
 * A shell tab's scrollback across relaunches, as main keeps it (right-sidebar/terminal/
 * revive-snapshot.ts and snapshot-persister.ts, with the fixes #61572, 817969f5a2, ee8d2b02d8): the
 * last screens a tab showed are saved while it runs and written back above the fresh shell the next
 * time it opens. The text handling here is main's: an escape scanner shared by the boot-gap filter
 * and the snapshot cleanup, and the rules for which part of a serialized buffer is kept.
 */

/** Scrollback lines serialized for a relaunch (VS Code's terminal.integrated.persistentSessionScrollback). */
export const REVIVE_SCROLLBACK = 200

/** At most this much of a tab's history is kept, so the saved tabs cannot exhaust local storage. */
export const MAX_REVIVE_CHARS = 48_000

/** A first save after quiet goes at once (`cmd; exit` is on disk before the window closes), then at most this often. */
export const SNAPSHOT_THROTTLE_MS = 750

const readEscapeSequence = (data: string, index: number): string | null => {
  if (data.charCodeAt(index) !== 0x1b || index + 1 >= data.length) return null
  const kind = data[index + 1] ?? ''
  if (kind === '[')
    for (let i = index + 2; i < data.length; i += 1) {
      const code = data.charCodeAt(i)
      if (code >= 0x40 && code <= 0x7e) return data.slice(index, i + 1)
    }
  if (kind === ']')
    for (let i = index + 2; i < data.length; i += 1) {
      if (data.charCodeAt(i) === 0x07) return data.slice(index, i + 1)
      if (data.charCodeAt(i) === 0x1b && data[i + 1] === '\\') return data.slice(index, i + 2)
    }
  // Character-set and other short ESC forms are three bytes (ESC ( B); taking only ESC+( would leave
  // the selector as printable text and disarm the boot-gap filter before the shell's first newline.
  if (['(', ')', '*', '+', '-', '.', '/'].includes(kind) && index + 2 < data.length)
    return data.slice(index, index + 3)
  return data.slice(index, Math.min(index + 2, data.length))
}

const stripEscapeSequences = (data: string): string => {
  let index = 0
  let text = ''
  while (index < data.length) {
    const sequence = readEscapeSequence(data, index)
    if (sequence) index += sequence.length
    else {
      text += data[index]
      index += 1
    }
  }
  return text
}

/** Only the escape sequences of a chunk: a clear-screen still applies while boot spacers and zsh's "%" go. */
const keepEscapeSequences = (data: string): string => {
  let index = 0
  let out = ''
  while (index < data.length) {
    const sequence = data.charCodeAt(index) === 0x1b ? readEscapeSequence(data, index) : null
    if (sequence) {
      out += sequence
      index += sequence.length
    } else index += 1
  }
  return out
}

const stripInitialPromptGap = (data: string): string => {
  let index = 0
  let prefix = ''
  while (index < data.length) {
    const sequence = readEscapeSequence(data, index)
    if (sequence) {
      prefix += sequence
      index += sequence.length
    } else if (data[index] === '\r' || data[index] === '\n') index += 1
    else return prefix + data.slice(index)
  }
  return prefix
}

/**
 * While armed, drop the fresh shell's leading blank rows so its first prompt sits right under the
 * replayed history (no starship `add_newline` gap). Answers the text to write, or null for nothing.
 * It only filters what is drawn: it never sends keys to the shell.
 */
export const bootGapFilter = (): ((data: string) => string | null) => {
  let armed = true
  return data => {
    if (!armed) return data
    const next = stripInitialPromptGap(data)
    if (!stripEscapeSequences(next).replace(/[\s%]/g, '')) return keepEscapeSequences(next) || null
    armed = false
    return next
  }
}

/** A row's content with escapes and whitespace removed: '' for a spacer, a prompt gap or zsh's `%`. */
const visibleText = (line: string): string => stripEscapeSequences(line).replace(/[\s%]/g, '')

/**
 * A serialized buffer without the shell's trailing idle prompt, which the fresh shell prints again
 * (otherwise two prompt bars). A spaced or multi-line prompt (starship, powerline) is the short block
 * after the last blank line; a single-line one (PowerShell `PS C:\..>`, bash `user@host:~$`) is the
 * last line. Command output is kept.
 */
export const cleanReviveSnapshot = (serialized: string): string => {
  const lines = serialized.split(/\r?\n/)
  while (lines.length && !visibleText(lines.at(-1) ?? '')) lines.pop()
  if (lines.length === 0) return ''
  const lastBlank = lines.findLastIndex(line => !visibleText(line))
  const spacedPrompt = lastBlank >= 0 && lines.length - 1 - lastBlank <= 3
  lines.length = spacedPrompt ? lastBlank : lines.length - 1
  return lines.join('\r\n')
}

/**
 * A buffer holding no real history: empty, or one line repeated (the idle prompt). Each relaunch of
 * an untouched tab used to add a prompt line this way (#61572); a real session varies.
 */
export const isIdlePromptOnly = (serialized: string): boolean => {
  const lines = serialized.split(/\r?\n/).map(visibleText).filter(Boolean)
  return lines.every(line => line === lines[0])
}

/** The newest part of a history that fits the cap. */
export const capRevive = (text: string): string =>
  text.length > MAX_REVIVE_CHARS ? text.slice(-MAX_REVIVE_CHARS) : text

/**
 * When to save a tab's screens (main's createSnapshotPersister): on a leading-edge throttle after
 * output. A session nobody typed into never re-saves (its buffer is the replayed history plus a fresh
 * prompt); if what it loaded held no real history it is cleared so an accumulation heals, otherwise
 * the earlier history is left as it was.
 */
export const snapshotPersister = (options: {
  readonly loaded: string
  readonly active: () => boolean
  readonly serialize: () => string
  readonly save: (revive: string) => void
  readonly now: () => number
  readonly later: (run: () => void, ms: number) => () => void
}): { readonly schedule: () => void; readonly cancel: () => void } => {
  let last = Number.NEGATIVE_INFINITY
  let pending: (() => void) | null = null
  const persist = () => {
    last = options.now()
    if (!options.active()) {
      if (options.loaded !== '' && isIdlePromptOnly(options.loaded)) options.save('')
      return
    }
    let snapshot: string
    try {
      snapshot = options.serialize()
    } catch {
      // Best effort: a failed serialize never breaks the live shell.
      return
    }
    options.save(capRevive(cleanReviveSnapshot(snapshot)))
  }
  return {
    schedule: () => {
      if (pending) return
      const elapsed = options.now() - last
      if (elapsed >= SNAPSHOT_THROTTLE_MS) return persist()
      pending = options.later(() => {
        pending = null
        persist()
      }, SNAPSHOT_THROTTLE_MS - elapsed)
    },
    cancel: () => {
      pending?.()
      pending = null
    },
  }
}

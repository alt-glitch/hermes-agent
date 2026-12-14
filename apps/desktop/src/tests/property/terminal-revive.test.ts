/**
 * A shell tab's saved scrollback (workspace/terminal-revive.ts) against main's own cases
 * (right-sidebar/terminal/revive-buffer.test.ts, from fixes 164d9126cc #61572 and 817969f5a2), and
 * the save rules main's snapshot persister follows: an untouched session never re-saves, an
 * accumulated idle prompt heals, the first save after quiet goes at once.
 */

import { describe, expect, test } from 'bun:test'
import fc from 'fast-check'

import {
  bootGapFilter,
  capRevive,
  cleanReviveSnapshot,
  isIdlePromptOnly,
  MAX_REVIVE_CHARS,
  SNAPSHOT_THROTTLE_MS,
  snapshotPersister,
} from '../../workspace/terminal-revive'
import { holds } from './support/holds'

const PS_PROMPT = 'PS C:\\Users\\Aleksandr>'

describe('isIdlePromptOnly (main)', () => {
  test('true for an empty or whitespace-only buffer', () => {
    expect(isIdlePromptOnly('')).toBe(true)
    expect(isIdlePromptOnly('\r\n  \r\n')).toBe(true)
  })
  test('true for a lone prompt, repeated prompts and gapped repeats', () => {
    expect(isIdlePromptOnly(PS_PROMPT)).toBe(true)
    expect(isIdlePromptOnly([PS_PROMPT, PS_PROMPT, PS_PROMPT].join('\r\n'))).toBe(true)
    expect(isIdlePromptOnly([PS_PROMPT, '', '', PS_PROMPT].join('\r\n'))).toBe(true)
  })
  test('false with a real command and output, or two different prompts', () => {
    expect(
      isIdlePromptOnly([PS_PROMPT, 'cd project', 'PS C:\\Users\\Aleksandr\\project>'].join('\r\n')),
    ).toBe(false)
    expect(isIdlePromptOnly([PS_PROMPT, 'PS C:\\Users\\Aleksandr\\project>'].join('\r\n'))).toBe(false)
  })
})

describe('cleanReviveSnapshot (main)', () => {
  test('drops a spaced trailing prompt block (starship) and a multi-line one (powerline)', () => {
    expect(cleanReviveSnapshot(['echo hi', 'hi', '', PS_PROMPT].join('\r\n'))).toBe('echo hi\r\nhi')
    expect(cleanReviveSnapshot(['work', '', '┌─ user@host ~/project', '└─$'].join('\r\n'))).toBe('work')
  })
  test('drops a single-line prompt with no blank line above it (PowerShell)', () => {
    expect(cleanReviveSnapshot(['echo hi', 'hi', PS_PROMPT].join('\r\n'))).toBe('echo hi\r\nhi')
    const history = ['cmd1', 'out1', 'cmd2', 'out2']
    expect(cleanReviveSnapshot([...history, PS_PROMPT].join('\r\n'))).toBe(history.join('\r\n'))
  })
  test('a lone prompt or blank buffer becomes empty', () => {
    expect(cleanReviveSnapshot(PS_PROMPT)).toBe('')
    expect(cleanReviveSnapshot([PS_PROMPT, '', ''].join('\r\n'))).toBe('')
    expect(cleanReviveSnapshot('')).toBe('')
    expect(cleanReviveSnapshot('\r\n  \r\n')).toBe('')
  })
})

const line = fc.stringMatching(/^[a-z $%>]{0,12}$/)

const visible = (text: string) => text.split(/\r?\n/).filter(row => row.replace(/[\s%]/g, '') !== '')

test('a cleaned snapshot is a prefix of the buffer that drops its last visible line', () => {
  holds(
    fc.property(fc.array(line, { maxLength: 12 }), lines => {
      const buffer = lines.join('\r\n')
      const cleaned = cleanReviveSnapshot(buffer)
      expect(buffer.startsWith(cleaned)).toBe(true)
      expect(visible(cleaned).length).toBeLessThan(Math.max(1, visible(buffer).length))
    }),
    300,
  )
})

test('the boot-gap filter drops only the leading blank rows, keeps their escapes, then passes everything', () => {
  const filter = bootGapFilter()
  expect(filter('\r\n\r\n')).toBeNull()
  expect(filter('\x1b[2J\r\n%\r\n')).toBe('\x1b[2J')
  expect(filter('\r\n\x1b(B$ ')).toBe('\x1b(B$ ')
  expect(filter('\r\n\r\nls\r\n')).toBe('\r\n\r\nls\r\n')
})

test('a history is capped to its newest part', () => {
  const long = 'x'.repeat(MAX_REVIVE_CHARS) + 'tail'
  expect(capRevive(long)).toHaveLength(MAX_REVIVE_CHARS)
  expect(capRevive(long).endsWith('tail')).toBe(true)
  expect(capRevive('short')).toBe('short')
})

/** A persister on a fake clock: what it saved, and whether it asked for the buffer. */
const rig = (loaded: string, active: boolean) => {
  let now = 10_000
  const saved: string[] = []
  let serialized = 0
  const timers: { at: number; run: () => void }[] = []
  const persister = snapshotPersister({
    loaded,
    active: () => active,
    serialize: () => {
      serialized += 1
      return ['echo hi', 'hi', PS_PROMPT].join('\r\n')
    },
    save: text => saved.push(text),
    now: () => now,
    later: (run, ms) => {
      const timer = { at: now + ms, run }
      timers.push(timer)
      return () => timers.splice(timers.indexOf(timer), 1)
    },
  })
  const advance = (ms: number) => {
    now += ms
    for (const timer of timers.filter(t => t.at <= now)) {
      timers.splice(timers.indexOf(timer), 1)
      timer.run()
    }
  }
  return { persister, saved, advance, serialized: () => serialized }
}

test('an untouched session never re-saves; an idle prompt it loaded is cleared; real history stays', () => {
  const idle = rig([PS_PROMPT, PS_PROMPT].join('\r\n'), false)
  idle.persister.schedule()
  expect(idle.serialized()).toBe(0)
  expect(idle.saved).toEqual([''])
  const kept = rig(['ls', 'a.txt', PS_PROMPT].join('\r\n'), false)
  kept.persister.schedule()
  expect(kept.serialized()).toBe(0)
  expect(kept.saved).toEqual([])
})

test('an active session saves its cleaned screens at once after quiet, then at most once a window', () => {
  const live = rig('', true)
  live.persister.schedule()
  expect(live.saved).toEqual(['echo hi\r\nhi'])
  live.persister.schedule()
  live.persister.schedule()
  expect(live.saved).toHaveLength(1)
  live.advance(SNAPSHOT_THROTTLE_MS)
  expect(live.saved).toHaveLength(2)
  live.persister.schedule()
  live.persister.cancel()
  live.advance(SNAPSHOT_THROTTLE_MS)
  expect(live.saved).toHaveLength(2)
})

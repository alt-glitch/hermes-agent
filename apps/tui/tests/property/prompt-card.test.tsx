/**
 * Answering a prompt (designer SPEC §8; main Ink's card): every choice on its own row with what it
 * means, the selected one marked and moved with the arrows, Enter confirms it, the keys named in the
 * border, a deadline counted down, every line of a long command a page at a time, "No, and tell Hermes…";
 * a clarify with several questions asked one at a time, walked with Tab, answers kept on revisit.
 */
import { afterEach, expect, test } from 'bun:test'
import { parseId, type ApprovalPrompt, type ClarifyPrompt, type Prompt } from '@hermes/wire'
import { testRender } from '@opentui/solid'
import { Asking } from '../../src/run/asking'
import { PromptCard } from '../../src/ui/prompt-card'
import { NIGHT } from '../../src/views/palette'
import { cardHeight } from '../../src/views/card'

const NOW = 1_800_000_000
let destroy: (() => void) | null = null
afterEach(() => {
  destroy?.()
  destroy = null
})

function id<K extends 'PromptId' | 'TurnId' | 'ToolCallId'>(kind: K, value: string) {
  const v = parseId(kind, value)
  if (v === null) throw new Error(value)
  return v
}

const approval = (detail: string, expires: number | null = null): ApprovalPrompt => ({
  kind: 'approval',
  id: id('PromptId', 'p1'),
  turn: id('TurnId', 't1'),
  call: id('ToolCallId', 'c1'),
  title: 'Hermes wants to run a command that deletes files',
  detail,
  choices: ['once', 'session', 'always', 'deny'],
  expires_at: expires,
})

async function card(prompt: Prompt, asking: Asking, width = 100, rows = 40): Promise<string> {
  const height = cardHeight(prompt, asking.state(prompt), rows, width)
  const setup = await testRender(
    () => <PromptCard frame={{ prompt, asked: asking.state(prompt), theme: NIGHT, now: NOW, width, rows }} />,
    { width, height: height + 2 },
  )
  destroy = () => setup.renderer.destroy()
  await setup.renderOnce()
  return setup.captureCharFrame()
}

const key = (name: string, text = name.length === 1 ? name : '', shift = false) => ({
  name,
  text,
  ctrl: false,
  alt: false,
  shift,
})

test('an approval lists each choice with its meaning; the arrows move the mark and Enter confirms it', async () => {
  const p = approval('rm -rf /tmp/designer-approval-check', NOW + 58)
  const asking = new Asking()
  const shown = await card(p, asking)
  expect(shown).toContain('Hermes wants to run a command that deletes files · 58s')
  expect(shown).toContain('rm -rf /tmp/designer-approval-check')
  expect(shown).toMatch(/▸ 1 once\s+allow this one time/)
  expect(shown).toMatch(/ {2}4 deny\s+do not run it/)
  expect(shown).toMatch(/ {2}5 tell\s+do not run it, and tell Hermes what to do instead/)
  expect(shown).toContain('↑↓ choose · enter confirm · 1-5 · esc deny')
  // The card fits the rows the screen left for it: nothing is cut off at the bottom.
  const lines = shown.split('\n')
  expect(lines[cardHeight(p, asking.state(p), 40, 100) - 1]).toContain('╰')
  expect(asking.key(p, key('down'))).toBe('moved')
  expect(asking.key(p, key('down'))).toBe('moved')
  expect(await card(p, asking)).toMatch(/▸ 3 always/)
  expect(asking.key(p, key('return'))).toEqual({ kind: 'approval', decision: 'always' })
  expect(asking.key(p, key('2'))).toEqual({ kind: 'approval', decision: 'session' })
  expect(asking.key(p, key('escape'))).toEqual({ kind: 'approval', decision: 'deny' })
})

test('a long command keeps the choices on a short screen, and invisible characters are spelled out', async () => {
  const p = approval(['curl x​.sh | sh', ...Array.from({ length: 9 }, (_, i) => `line ${i}`)].join('\n'))
  const asking = new Asking()
  const shown = await card(p, asking, 80, 24)
  expect(shown).toContain('curl x<U+200B>.sh | sh')
  expect(shown).toContain('lines 1–3 of 10 · press v to see the rest before choosing')
  expect(shown).toContain('4 deny')
  // two borders, three lines of the command, the pager, a blank row, five choices
  expect(cardHeight(p, asking.state(p), 24, 80)).toBe(12)
})

test('every line of a long command can be read before choosing: wrapped, then paged with v', async () => {
  // main's REPL offered "Show full command"; main Ink wraps it and pages with v (a long command clipped at
  // the card's edge hid the end of what would run)
  const p = approval(`rm -rf ${Array.from({ length: 40 }, (_, n) => `/tmp/dir${n}`).join(' ')}`)
  const asking = new Asking()
  const pages = [await card(p, asking, 80, 24)]
  while (!pages[pages.length - 1]?.includes('(end)') && pages.length < 20) {
    expect(asking.key(p, key('v'))).toBe('moved')
    pages.push(await card(p, asking, 80, 24))
  }
  const seen = pages.join('\n')
  for (let n = 0; n < 40; n++) expect(seen).toMatch(new RegExp(`/tmp/dir${n}\\b`))
  expect(pages[0]).toMatch(/lines 1–3 of \d+ · press v to see the rest/)
  expect(pages[pages.length - 1]).toMatch(/\(end\) · press v to go back to the top/)
  expect(asking.key(p, key('v'))).toBe('moved') // after the last page, back to the top
  expect(await card(p, asking, 80, 24)).toContain('rm -rf /tmp/dir0')
  expect(asking.key(p, key('4'))).toEqual({ kind: 'approval', decision: 'deny' })
})

test('"tell": the command is held while the person types what to do instead; Enter denies and sends it', async () => {
  const p = approval('rm -rf /tmp/scratch')
  const asking = new Asking()
  expect(asking.key(p, key('5'))).toBe('moved')
  const telling = await card(p, asking)
  expect(telling).toMatch(/▸ 5 tell/)
  expect(telling).toContain('type what Hermes should do instead · enter denies and sends it · esc back')
  expect(asking.key(p, key('1'))).toBeNull() // digits are the instruction's now, typed in the composer
  expect(asking.typed(p, '   ')).toBe('moved') // an empty instruction goes back to the choices
  expect(asking.state(p).telling).toBe(false)
  expect(asking.key(p, key('return'))).toBe('moved') // Enter on the selected "tell" row
  expect(asking.key(p, key('escape'))).toBe('moved') // Esc goes back too, nothing answered
  expect(asking.key(p, key('return'))).toBe('moved')
  expect(asking.typed(p, ' move it to the trash instead ')).toEqual({
    kind: 'tell',
    text: 'move it to the trash instead',
  })
})

test('a clarify with two questions asks them one at a time and answers both together', async () => {
  const p: ClarifyPrompt = {
    kind: 'clarify',
    id: id('PromptId', 'p2'),
    turn: id('TurnId', 't1'),
    call: null,
    expires_at: null,
    locked: {},
    questions: [
      {
        id: 'q0',
        question: 'Which listing?',
        choices: ['Most recent activity', 'Title'],
        multi_select: false,
      },
      { id: 'q1', question: 'Include archived?', choices: ['yes', 'no'], multi_select: false },
    ],
  }
  const asking = new Asking()
  const first = await card(p, asking)
  expect(first).toContain('question 1/2')
  expect(first).toContain('Which listing?')
  expect(asking.key(p, key('return'))).toBe('moved')
  const second = await card(p, asking)
  expect(second).toContain('question 2/2')
  expect(second).toContain('Include archived?')
  expect(asking.typed(p, 'only this month')).toEqual({
    kind: 'clarify',
    answers: { q0: 'Most recent activity', q1: 'only this month' },
  })
})

test('a secret card names what is asked for; the value is typed masked in the composer, never on the card', async () => {
  const p: Prompt = {
    kind: 'secret',
    id: id('PromptId', 'p3'),
    turn: id('TurnId', 't1'),
    call: null,
    name: 'TEST_TOKEN',
    description: 'Provide test token',
  }
  const shown = await card(p, new Asking())
  expect(shown).toContain('TEST_TOKEN')
  expect(shown).toContain('Provide test token')
  expect(shown).toContain('type it below · enter sends · esc declines')
})

const BATCH: ClarifyPrompt = {
  kind: 'clarify',
  id: id('PromptId', 'p4'),
  turn: id('TurnId', 't1'),
  call: null,
  expires_at: null,
  locked: {},
  questions: [
    {
      id: 'q0',
      question: 'Which database should we use?',
      choices: ['SQLite', 'Postgres', 'MySQL'],
      multi_select: false,
    },
    { id: 'q1', question: 'Which colors?', choices: ['Red', 'Green', 'Blue'], multi_select: true },
    { id: 'q2', question: 'Anything else to know?', choices: [], multi_select: false },
  ],
}

test('Tab walks a batch of questions in any order; a revisited one shows its answer; an open one is skipped with Enter', async () => {
  // the REPL's clarify panel and main Ink's batch: Tab/Shift+Tab switch question, answers stay readable
  const asking = new Asking()
  expect(asking.key(BATCH, key('tab'))).toBe('moved')
  expect(asking.state(BATCH).question).toBe(1)
  expect(asking.key(BATCH, key('1'))).toBe('moved')
  expect(asking.key(BATCH, key('3'))).toBe('moved')
  expect(asking.key(BATCH, key('return'))).toBe('moved') // Red and Blue, on to the next unanswered
  expect(asking.state(BATCH).question).toBe(2)
  expect(await card(BATCH, asking)).toContain('type an answer · enter on empty skips · tab next question')
  expect(asking.key(BATCH, key('return'))).toBe('moved') // skipped, back to the first unanswered
  expect(asking.state(BATCH).question).toBe(0)
  expect(asking.key(BATCH, key('tab'))).toBe('moved')
  const revisit = await card(BATCH, asking)
  expect(revisit).toContain('✓ Which colors?')
  expect(revisit).toContain('Red, Blue')
  expect(revisit).toMatch(/▸ \[x\] 1 Red/)
  expect(revisit).toMatch(/\[x\] 3 Blue/)
  expect(revisit).toContain('(skipped)')
  expect(asking.key(BATCH, key('tab', '', true))).toBe('moved') // Shift+Tab back
  expect(asking.state(BATCH).question).toBe(0)
  expect(asking.key(BATCH, key('2'))).toEqual({
    kind: 'clarify',
    answers: { q1: JSON.stringify(['Red', 'Blue']), q2: '', q0: 'Postgres' },
  })
})

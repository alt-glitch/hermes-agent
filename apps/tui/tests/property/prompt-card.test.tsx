/**
 * Answering a prompt (designer SPEC §8; main Ink's card): every choice on its own row with what it
 * means, the selected one marked and moved with the arrows, Enter confirms it, the keys named in the
 * border, a deadline counted down; a clarify with several questions asked one at a time.
 */
import { afterEach, expect, test } from 'bun:test'
import { parseId, type ApprovalPrompt, type ClarifyPrompt, type Prompt } from '@hermes/wire'
import { testRender } from '@opentui/solid'
import { Asking } from '../../src/run/asking'
import { PromptCard } from '../../src/ui/prompt-card'
import { NIGHT } from '../../src/views/palette'
import { cardHeight } from '../../src/views/screen'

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
  const height = cardHeight(prompt, rows)
  const setup = await testRender(
    () => <PromptCard frame={{ prompt, asked: asking.state(prompt), theme: NIGHT, now: NOW, width, rows }} />,
    { width, height: height + 2 },
  )
  destroy = () => setup.renderer.destroy()
  await setup.renderOnce()
  return setup.captureCharFrame()
}

const key = (name: string, text = name.length === 1 ? name : '') => ({
  name,
  text,
  ctrl: false,
  alt: false,
  shift: false,
})

test('an approval lists each choice with its meaning; the arrows move the mark and Enter confirms it', async () => {
  const p = approval('rm -rf /tmp/designer-approval-check', NOW + 58)
  const asking = new Asking()
  const shown = await card(p, asking)
  expect(shown).toContain('Hermes wants to run a command that deletes files · 58s')
  expect(shown).toContain('rm -rf /tmp/designer-approval-check')
  expect(shown).toMatch(/▸ 1 once\s+allow this one time/)
  expect(shown).toMatch(/ {2}4 deny\s+do not run it/)
  expect(shown).toContain('↑↓ choose · enter confirm · 1-4 · esc deny')
  // The card fits the rows the screen left for it: nothing is cut off at the bottom.
  const lines = shown.split('\n')
  expect(lines[cardHeight(p, 40) - 1]).toContain('╰')
  expect(asking.key(p, key('down'))).toBe('moved')
  expect(asking.key(p, key('down'))).toBe('moved')
  expect(await card(p, asking)).toMatch(/▸ 3 always/)
  expect(asking.key(p, key('return'))).toEqual({ kind: 'approval', decision: 'always' })
  expect(asking.key(p, key('2'))).toEqual({ kind: 'approval', decision: 'session' })
  expect(asking.key(p, key('escape'))).toEqual({ kind: 'approval', decision: 'deny' })
})

test('a long command keeps the choices on a short screen, and invisible characters are spelled out', async () => {
  const p = approval(['curl x​.sh | sh', ...Array.from({ length: 9 }, (_, i) => `line ${i}`)].join('\n'))
  const shown = await card(p, new Asking(), 80, 24)
  expect(shown).toContain('curl x<U+200B>.sh | sh')
  expect(shown).toContain('… 7 more lines')
  expect(shown).toContain('4 deny')
  expect(cardHeight(p, 24)).toBeLessThanOrEqual(11)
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

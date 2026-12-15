/**
 * OS notifications for followed chats (notify/chats.ts), on the wire's own frames from the server
 * model and the real transcript reducer: what deserves one (a prompt the stream opened, a turn it
 * ended), never twice and never for what a reset brought back (main e9bb4c3951); when it shows and
 * how it reads (main eb7687b995, 1879088d3f, 6086a87cc9, 484de065a8, 964099c3a1); and the buttons and
 * clicks coming back through the bridge, answered through the chat's own backend (09047ec69c).
 */

import { describe, expect, test } from 'bun:test'
import type { Bridge } from '@hermes/desktop-ipc'
import type { Answer, ApprovalPrompt, EventFrame, PromptId, SessionId } from '@hermes/wire'
import { newSessionId } from '@hermes/wire'
import fc from 'fast-check'

import { createStore } from '../../core/store'
import { loadTranslator } from '../../i18n/load'
import { chatAlert, chatNotice, createChatAlerts, type ChatAlert, type Moment } from '../../notify/chats'
import { ALERTS_KEY, MUTED_KEY } from '../../notify/preferences'
import { emptyTranscript, receive } from '../../transcript/reduce'
import type { Transcript } from '../../transcript/types'
import { conversation, simulate, type Simulation } from './support/server-model'

const t = await loadTranslator('en')

type Step =
  | { readonly m: 'next' }
  | { readonly m: 'replay'; readonly back: number }
  | { readonly m: 'reset'; readonly ahead: number }

const step: fc.Arbitrary<Step> = fc.oneof(
  fc.constant({ m: 'next' as const }),
  fc.constant({ m: 'next' as const }),
  fc.record({ m: fc.constant('replay' as const), back: fc.integer({ min: 1, max: 8 }) }),
  fc.record({ m: fc.constant('reset' as const), ahead: fc.nat(10) }),
)

interface Seen {
  readonly alert: ChatAlert
  /** The prompt or turn it is about. */
  readonly about: string
  /** Prompt ids the resets received before it carried. */
  readonly reset: ReadonlySet<string>
}

const aboutOf = (alert: ChatAlert, frame: EventFrame): string =>
  alert.kind === 'approval' || alert.kind === 'input'
    ? alert.prompt.id
    : frame.event.kind === 'turn.finished'
      ? frame.event.turn
      : ''

/** Deliver `sim` the way a window receives it (`steps`, then the rest in order), noting every alert. */
const deliver = (sim: Simulation, steps: readonly Step[]): Seen[] => {
  let held: Transcript = emptyTranscript(sim.session)
  let pos = 0
  let floor = 0
  const reset = new Set<string>()
  const seen: Seen[] = []
  const take = (frame: EventFrame) => {
    const before = held
    held = receive(held, frame)
    const alert = chatAlert(frame.event, before, held)
    if (alert) seen.push({ alert, about: aboutOf(alert, frame), reset: new Set(reset) })
  }
  const resetTo = (k: number) => {
    const state = sim.states[k]
    if (state === undefined) return
    for (const prompt of state.prompts) reset.add(prompt.id)
    take({ session: sim.session, epoch: sim.epoch, seq: k, event: { kind: 'reset', state } })
    pos = k
    floor = k
  }
  resetTo(0)
  for (const s of steps) {
    if (s.m === 'next') {
      const frame = sim.frames[pos]
      if (frame === undefined) continue
      take(frame)
      pos += 1
    } else if (s.m === 'replay') {
      for (let seq = Math.max(floor + 1, pos - s.back + 1); seq <= pos; seq++) {
        const frame = sim.frames[seq - 1]
        if (frame) take(frame)
      }
    } else resetTo(Math.min(pos + s.ahead, sim.frames.length))
  }
  while (pos < sim.frames.length) {
    const frame = sim.frames[pos]
    if (frame) take(frame)
    pos += 1
  }
  return seen
}

/** What a window that saw every frame once must be told, in order. */
const expected = (sim: Simulation): string[] =>
  sim.frames.flatMap(frame => {
    const e = frame.event
    if (e.kind === 'prompt.opened')
      return [`${e.prompt.kind === 'approval' ? 'approval' : 'input'}:${e.prompt.id}`]
    if (e.kind !== 'turn.finished' || e.outcome === 'interrupted') return []
    return [`${e.outcome === 'failed' ? 'turnError' : 'turnDone'}:${e.turn}`]
  })

describe('chat alerts from the stream', () => {
  test('a window that sees every frame once is told of each opened prompt and each ended turn, once', () => {
    fc.assert(
      fc.property(conversation, spec => {
        const sim = simulate(spec)
        const seen = deliver(sim, [])
        expect(seen.map(s => `${s.alert.kind}:${s.about}`)).toEqual(expected(sim))
      }),
      { numRuns: 300 },
    )
  })

  test('replays and resets never tell twice, never tell what a reset carried, never invent', () => {
    fc.assert(
      fc.property(conversation, fc.array(step, { maxLength: 30 }), (spec, steps) => {
        const sim = simulate(spec)
        const seen = deliver(sim, steps)
        const abouts = seen.map(s => s.about)
        expect(new Set(abouts).size).toBe(abouts.length)
        const possible = new Set(expected(sim))
        for (const s of seen) {
          expect(possible.has(`${s.alert.kind}:${s.about}`)).toBe(true)
          if (s.alert.kind === 'approval' || s.alert.kind === 'input')
            expect(s.reset.has(s.about)).toBe(false)
        }
      }),
      { numRuns: 300 },
    )
  })

  test("a finished turn's alert carries its reply", () => {
    const sim = simulate({
      turns: [
        {
          prompt: 'yes',
          attach: false,
          mine: false,
          queued: false,
          steer: false,
          notice: false,
          rounds: [],
          final: { reasoning: '', text: 'Done. ok', cuts: [] },
          end: 'answered',
          breakAt: 0,
        },
      ],
      refused: [],
    })
    const done = deliver(sim, []).find(s => s.alert.kind === 'turnDone')
    expect(done?.alert).toEqual({ kind: 'turnDone', reply: 'Done. ok' })
  })
})

const session = newSessionId()
const other = newSessionId()
const approval: ApprovalPrompt = {
  kind: 'approval',
  id: 'p1' as PromptId,
  turn: 't1' as ApprovalPrompt['turn'],
  call: null,
  title: 'Run a command',
  detail: 'rm -rf build',
  choices: ['once', 'session', 'always', 'deny'],
  expires_at: null,
}
const moment = (over: Partial<Moment> = {}): Moment => ({
  away: false,
  active: session,
  alerts: {},
  muted: false,
  ...over,
})

describe('when a chat alert shows and how it reads', () => {
  test('a blocking prompt breaks through for another chat, names it and offers Approve and Reject', () => {
    expect(
      chatNotice({ kind: 'approval', prompt: approval }, session, 'Fix the flaky test', moment(), t),
    ).toBeNull()
    const notice = chatNotice(
      { kind: 'approval', prompt: approval },
      other,
      'Fix the flaky test',
      moment(),
      t,
    )
    expect(notice).toEqual({
      kind: 'approval',
      title: 'Approval needed — Fix the flaky test',
      body: 'rm -rf build',
      silent: false,
      actions: [
        { id: 'approve', text: 'Approve' },
        { id: 'reject', text: 'Reject' },
      ],
    })
    // Away, the chat on screen notifies too.
    expect(
      chatNotice({ kind: 'approval', prompt: approval }, session, null, moment({ away: true }), t),
    ).not.toBeNull()
  })

  test('a chat with no name yet is named by its id tail; a long name is cut', () => {
    const unnamed = chatNotice({ kind: 'approval', prompt: approval }, other, null, moment(), t)
    expect(unnamed?.title).toBe(`Approval needed — #${other.slice(-6)}`)
    const long = chatNotice({ kind: 'approval', prompt: approval }, other, 'x'.repeat(200), moment(), t)
    expect(long?.title).toBe(`Approval needed — ${'x'.repeat(80)}…`)
  })

  test('a question names its questions; a secret its description', () => {
    const clarify: ChatAlert = {
      kind: 'input',
      prompt: {
        kind: 'clarify',
        id: 'p2' as PromptId,
        turn: 't1' as ApprovalPrompt['turn'],
        call: null,
        questions: [
          { id: 'q0', question: 'Which branch?', choices: [], multi_select: false },
          { id: 'q1', question: 'Push?', choices: ['yes', 'no'], multi_select: false },
        ],
        expires_at: null,
      },
    }
    expect(chatNotice(clarify, other, 'Release', moment(), t)).toMatchObject({
      title: 'Input needed — Release',
      body: 'Which branch? · Push?',
      actions: [],
    })
  })

  test('finished and failed turns notify only while away; another chat is named in the title', () => {
    const done: ChatAlert = { kind: 'turnDone', reply: 'All tests pass.' }
    expect(chatNotice(done, session, 'Fix', moment(), t)).toBeNull()
    expect(chatNotice(done, other, 'Fix', moment(), t)).toBeNull()
    const here = chatNotice(done, session, 'Fix', moment({ away: true }), t)
    expect(here).toMatchObject({ title: t.t('notifications.native.turnDoneTitle'), body: 'All tests pass.' })
    const there = chatNotice(done, other, 'Fix', moment({ away: true }), t)
    expect(there?.title).toBe(`${t.t('notifications.native.turnDoneTitle')} — Fix`)
    const failed = chatNotice(
      { kind: 'turnError', error: 'The provider refused.' },
      session,
      null,
      moment({ away: true }),
      t,
    )
    expect(failed).toMatchObject({ title: 'Turn failed', body: 'The provider refused.' })
  })

  test("a finished turn's body is its reply cut to 140, else the generic phrase, never the chat's name", () => {
    const away = moment({ away: true })
    const empty = chatNotice({ kind: 'turnDone', reply: '  ' }, session, 'My secret plan', away, t)
    expect(empty?.body).toBe('Message complete.')
    const none = chatNotice({ kind: 'turnDone', reply: '' }, session, 'My secret plan', away, t)
    expect(none?.body).toBe('Message complete.')
    const long = chatNotice({ kind: 'turnDone', reply: 'y'.repeat(300) }, session, 'My secret plan', away, t)
    expect(long?.body).toBe('y'.repeat(140))
  })

  test('the switches and the sounds mute', () => {
    const away = moment({ away: true })
    const done: ChatAlert = { kind: 'turnDone', reply: 'ok' }
    expect(chatNotice(done, session, null, { ...away, alerts: { all: false } }, t)).toBeNull()
    expect(chatNotice(done, session, null, { ...away, alerts: { turnDone: false } }, t)).toBeNull()
    expect(chatNotice(done, session, null, { ...away, alerts: { approval: false } }, t)).not.toBeNull()
    expect(chatNotice(done, session, null, { ...away, muted: true }, t)?.silent).toBe(true)
  })
})

/** A bridge that records what the window asked and lets the test push main's answers. */
const fakeBridge = () => {
  const shown: unknown[] = []
  const logged: unknown[] = []
  const listeners = new Map<string, ((payload: never) => void)[]>()
  const bridge = {
    invoke: (async (channel: string, params: unknown) => {
      if (channel === 'notify.show') shown.push(params)
      return true
    }) as Bridge['invoke'],
    send: ((channel: string, params: unknown) => {
      if (channel === 'log.write') logged.push(params)
    }) as Bridge['send'],
    on: ((channel: string, listener: (payload: never) => void) => {
      listeners.set(channel, [...(listeners.get(channel) ?? []), listener])
      return () =>
        listeners.set(
          channel,
          (listeners.get(channel) ?? []).filter(l => l !== listener),
        )
    }) as Bridge['on'],
  }
  const push = (channel: string, payload: unknown) => {
    for (const listener of listeners.get(channel) ?? []) listener(payload as never)
  }
  return { bridge, shown, logged, push }
}

const opened = (prompt: ApprovalPrompt) => {
  const before = emptyTranscript(other)
  const after = { ...before, prompts: [prompt] }
  return { event: { kind: 'prompt.opened' as const, prompt }, before, after }
}

const setup = (open = true) => {
  const fake = fakeBridge()
  const answers: { owner: string; session: SessionId; prompt: PromptId; answer: Answer }[] = []
  const showed: string[] = []
  const alerts = createChatAlerts({
    bridge: fake.bridge,
    translator: createStore(t),
    prefs: createStore<Readonly<Record<string, string>>>({ [MUTED_KEY]: 'true', [ALERTS_KEY]: '{}' }),
    kv: { get: () => null, set: () => {}, remove: () => {}, keys: () => [], subscribe: () => () => {} },
    active: () => session,
    away: () => false,
    name: () => 'Deploy',
    open: () => open,
    respond: async (owner, s, prompt, answer) => {
      answers.push({ owner, session: s, prompt, answer })
    },
    show: (owner, s) => showed.push(`${owner}/${s}`),
  })
  const stop = alerts.listen()
  return { ...fake, alerts, answers, showed, stop }
}

describe('chat alerts through the bridge', () => {
  test("an approval's buttons answer it through the chat's own profile; a click shows the chat", async () => {
    const w = setup()
    const { event, before, after } = opened(approval)
    w.alerts.observe('work', other, event, before, after)
    expect(w.shown).toEqual([
      {
        id: 'chat:1',
        kind: 'approval',
        sessionId: other,
        title: 'Approval needed — Deploy',
        body: 'rm -rf build',
        silent: true,
        actions: [
          { id: 'approve', text: 'Approve' },
          { id: 'reject', text: 'Reject' },
        ],
      },
    ])
    w.push('notify.action', { id: 'chat:1', sessionId: other, actionId: 'reject' })
    w.push('notify.action', { id: 'chat:1', sessionId: other, actionId: 'approve' })
    await Promise.resolve()
    expect(w.answers).toEqual([
      { owner: 'work', session: other, prompt: approval.id, answer: { kind: 'approval', decision: 'deny' } },
      { owner: 'work', session: other, prompt: approval.id, answer: { kind: 'approval', decision: 'once' } },
    ])
    w.push('notify.clicked', { id: 'chat:1', sessionId: other })
    // Another feature's notification (the inbox's) is not this window's chat.
    w.push('notify.clicked', { id: 'inbox:local:work:x', sessionId: null })
    expect(w.showed).toEqual([`work/${other}`])
    w.stop()
    w.push('notify.clicked', { id: 'chat:1', sessionId: other })
    expect(w.showed).toHaveLength(1)
  })

  test('a button for a prompt that closed meanwhile answers nothing', async () => {
    const w = setup(false)
    const { event, before, after } = opened(approval)
    w.alerts.observe('work', other, event, before, after)
    w.push('notify.action', { id: 'chat:1', sessionId: other, actionId: 'approve' })
    await Promise.resolve()
    expect(w.answers).toEqual([])
  })
})

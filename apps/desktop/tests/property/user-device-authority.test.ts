/**
 * The authority over "Execution on this computer" (main/user-device/authority.ts), driven by random
 * sequences of settings changes, consent, grants, commands, cancels and releases from several agents
 * and chats, against a model of main's authority.ts. main's authority.test.ts cases (a grant for its own chat,
 * Off refuses even an older grant, Ask by default, expiry, another chat's or an unknown or released grant,
 * another device, Always vs Ask, cancel by id, a reused exec id) are each covered here or in
 * user-device-settings.test.ts; the replays named in the commits are mutations of this port. What is asked:
 * - a command runs only on a grant this app minted for that agent's chat, unexpired, while the agent
 *   is not Off; the agent is the profile the backend named, never the one on screen;
 * - Off denies authorize, refuses grant and exec, and stops that agent's running commands; any change
 *   of an agent's setting revokes its grants (and those of its machine's unnamed requests);
 * - Always mints a session grant at once; Ask asks the page;
 * - a request for another device id answers 4404; refusals answer 4403; no shell answers 4500;
 * - only the chat whose grant started a command may cancel it; only its owner may release a grant.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import type { UserDeviceAgent, UserDeviceMode } from '@hermes/desktop-ipc'
import { DEVICE_CANNOT_RUN, DEVICE_NOT_THIS, DEVICE_REFUSED, userDeviceAgentKey } from '@hermes/desktop-ipc'
import { GRANT_TTL_S, UserDeviceAuthority } from '../../main/user-device/authority.ts'
import type { DeviceExecOutcome, DeviceExecSpec } from '../../main/user-device/executor.ts'

const DEVICE = 'device-0001'

/** Commands that run until told: each resolves when finished or cancelled. */
class FakeRunner {
  readonly started: { spec: DeviceExecSpec; cancelled: boolean; finish: (o: DeviceExecOutcome) => void }[] =
    []
  run = (spec: DeviceExecSpec) => {
    const { promise: done, resolve: finish } = Promise.withResolvers<DeviceExecOutcome>()
    const entry = { spec, cancelled: false, finish }
    this.started.push(entry)
    return {
      done,
      cancel: () => {
        entry.cancelled = true
        finish({ output: '', exit_code: 130, truncated: false })
      },
    }
  }
}

const setup = (agents: Record<string, UserDeviceMode> = {}, shell: string | null = '/bin/bash') => {
  let now = 1_000_000
  let minted = 0
  const runner = new FakeRunner()
  const authority = new UserDeviceAuthority({
    deviceId: DEVICE,
    agents,
    shell: () => shell,
    execHost: () => ({ env: {}, isWindows: false, spawnCwd: '/home/me' }),
    run: runner.run,
    now: () => now,
    mintGrant: () => `grant-${(minted += 1)}`,
  })
  return { authority, runner, advance: (ms: number) => (now += ms) }
}

const exec = (grant: string, execId = 'e1') => ({
  device_id: DEVICE,
  exec_id: execId,
  command: 'true',
  grant,
})
const work: UserDeviceAgent = { connection: null, profile: 'work' }
const home: UserDeviceAgent = { connection: null, profile: 'default' }
const remote: UserDeviceAgent = { connection: 'box', profile: 'work' }

test('Ask asks, Always grants a session, Off denies; another device id is 4404', () => {
  const { authority } = setup({ [userDeviceAgentKey(remote)]: 'always', [userDeviceAgentKey(home)]: 'off' })
  expect(authority.authorize(DEVICE, 's', work)).toEqual({ ok: true, result: { ask: true } })
  expect(authority.authorize(DEVICE, 's', remote)).toEqual({
    ok: true,
    result: { grant: 'grant-1', scope: 'session', expires_in_s: GRANT_TTL_S.session },
  })
  expect(authority.authorize(DEVICE, 's', home)).toEqual({
    ok: true,
    result: { denied: true, reason: 'off' },
  })
  expect(authority.authorize('other-device', 's', work)).toMatchObject({ ok: false, code: DEVICE_NOT_THIS })
})

test("a request that names no agent is judged by its machine's strictest setting, never Always", () => {
  const { authority } = setup({ [userDeviceAgentKey(remote)]: 'always' })
  expect(authority.authorize(DEVICE, 's', { connection: 'box', profile: null })).toEqual({
    ok: true,
    result: { ask: true },
  })
  authority.setMode({ connection: 'box', profile: 'other' }, 'off')
  expect(authority.authorize(DEVICE, 's', { connection: 'box', profile: null })).toMatchObject({
    result: { denied: true },
  })
  // Another machine's Off does not reach this one.
  expect(authority.authorize(DEVICE, 's', { connection: null, profile: null })).toEqual({
    ok: true,
    result: { ask: true },
  })
})

test('a grant runs only its own chat and agent, until it expires; no shell is 4500', async () => {
  const { authority, runner, advance } = setup()
  const grant = authority.grant(work, 's1', 'once')
  if (!grant.ok || !('grant' in grant.result)) throw new Error('no grant')
  const g = grant.result.grant
  expect(await authority.exec(exec(g), 's2', work)).toMatchObject({ ok: false, code: DEVICE_REFUSED })
  expect(await authority.exec(exec(g), 's1', home)).toMatchObject({ ok: false, code: DEVICE_REFUSED })
  expect(await authority.exec(exec('forged'), 's1', work)).toMatchObject({ ok: false, code: DEVICE_REFUSED })
  const running = authority.exec({ ...exec(g), timeout_s: 0 }, 's1', work)
  expect(runner.started[0]?.spec.timeoutMs).toBe(180_000)
  runner.started[0]?.finish({ output: 'ok', exit_code: 0, truncated: false })
  expect(await running).toEqual({ ok: true, result: { output: 'ok', exit_code: 0, truncated: false } })
  advance(GRANT_TTL_S.once * 1000)
  expect(await authority.exec(exec(g, 'e2'), 's1', work)).toEqual({
    ok: false,
    code: DEVICE_REFUSED,
    message: 'The grant has expired.',
  })
  const { authority: shellless } = setup({}, null)
  const other = shellless.grant(work, 's1', 'session')
  if (!other.ok || !('grant' in other.result)) throw new Error('no grant')
  expect(await shellless.exec(exec(other.result.grant), 's1', work)).toMatchObject({
    ok: false,
    code: DEVICE_CANNOT_RUN,
  })
})

test('a live exec id cannot be reused; only the chat that started a command may cancel it', async () => {
  const { authority, runner } = setup()
  const grant = authority.grant(work, 's1', 'session')
  if (!grant.ok || !('grant' in grant.result)) throw new Error('no grant')
  const first = authority.exec(exec(grant.result.grant), 's1', work)
  expect(await authority.exec(exec(grant.result.grant), 's1', work)).toMatchObject({ code: DEVICE_REFUSED })
  expect(authority.cancel(DEVICE, 'e1', 's2', work)).toEqual({ ok: true, result: { cancelled: false } })
  expect(authority.cancel(DEVICE, 'e1', 's1', home)).toEqual({ ok: true, result: { cancelled: false } })
  expect(runner.started[0]?.cancelled).toBe(false)
  expect(authority.cancel(DEVICE, 'e1', 's1', work)).toEqual({ ok: true, result: { cancelled: true } })
  expect((await first).ok).toBe(true)
})

// The random walk: agents x chats x operations, checked against a model of grants and modes.
const agents = [work, home, remote, { connection: 'box', profile: null }] as const
const op = fc.oneof(
  fc.record({
    kind: fc.constant('mode' as const),
    agent: fc.nat(2),
    mode: fc.constantFrom<UserDeviceMode>('off', 'ask', 'always'),
  }),
  fc.record({
    kind: fc.constant('grant' as const),
    agent: fc.nat(3),
    session: fc.nat(1),
    scope: fc.constantFrom('once' as const, 'session' as const),
  }),
  fc.record({ kind: fc.constant('authorize' as const), agent: fc.nat(3), session: fc.nat(1) }),
  fc.record({ kind: fc.constant('exec' as const), agent: fc.nat(3), session: fc.nat(1), grant: fc.nat(3) }),
  fc.record({
    kind: fc.constant('release' as const),
    agent: fc.nat(3),
    session: fc.nat(1),
    grant: fc.nat(3),
  }),
  fc.record({ kind: fc.constant('time' as const), ms: fc.integer({ min: 0, max: 3 * 60 * 1000 }) }),
)

interface ModelGrant {
  agent: string
  session: string
  expiresAt: number
  live: boolean
}

test('any sequence: a command starts only on a live grant minted for that agent and chat, while it is not Off', async () => {
  await fc.assert(
    fc.asyncProperty(fc.array(op, { maxLength: 40 }), async ops => {
      const { authority, runner, advance } = setup()
      const granted: (string | null)[] = []
      const model = new Map<string, ModelGrant>()
      let now = 1_000_000
      for (const step of ops) {
        if (step.kind === 'time') {
          advance(step.ms)
          now += step.ms
          continue
        }
        if (step.kind === 'mode') {
          const agent = agents[step.agent] ?? work
          const changed = authority.modeFor(agent) !== step.mode
          authority.setMode(agent, step.mode)
          if (changed) {
            const keys = new Set([userDeviceAgentKey(agent), userDeviceAgentKey({ ...agent, profile: null })])
            for (const entry of model.values()) if (keys.has(entry.agent)) entry.live = false
          }
          continue
        }
        const agent = agents[step.agent] ?? work
        const session = `s${step.session}`
        if (step.kind === 'grant' || step.kind === 'authorize') {
          const answer =
            step.kind === 'grant'
              ? authority.grant(agent, session, step.scope)
              : authority.authorize(DEVICE, session, agent)
          const off = authority.modeFor(agent) === 'off'
          if (answer.ok && 'grant' in answer.result) {
            expect(off).toBe(false)
            if (step.kind === 'authorize') expect(authority.modeFor(agent)).toBe('always')
            granted.push(answer.result.grant)
            model.set(answer.result.grant, {
              agent: userDeviceAgentKey(agent),
              session,
              expiresAt: now + answer.result.expires_in_s * 1000,
              live: true,
            })
          } else if (step.kind === 'grant') expect(off).toBe(true)
          continue
        }
        const grant = granted[step.grant] ?? 'never-minted'
        const entry = model.get(grant)
        if (step.kind === 'release') {
          const answer = authority.release(DEVICE, grant, session, agent)
          const owns =
            entry !== undefined &&
            entry.live &&
            entry.agent === userDeviceAgentKey(agent) &&
            entry.session === session
          expect(answer).toEqual({ ok: true, result: { released: owns } })
          if (owns && entry !== undefined) entry.live = false
          continue
        }
        const before = runner.started.length
        const pending = authority.exec(exec(grant, `e${before}`), session, agent)
        const allowed =
          entry !== undefined &&
          entry.live &&
          entry.expiresAt > now &&
          entry.agent === userDeviceAgentKey(agent) &&
          entry.session === session &&
          authority.modeFor(agent) !== 'off'
        expect(runner.started.length).toBe(allowed ? before + 1 : before)
        if (entry !== undefined && entry.expiresAt <= now) entry.live = false
        runner.started.at(-1)?.finish({ output: '', exit_code: 0, truncated: false })
        expect((await pending).ok).toBe(allowed)
      }
    }),
    { numRuns: 600 },
  )
})

test("any change of an agent's setting revokes its grants and its machine's unnamed ones; others keep theirs", () => {
  const { authority } = setup()
  const unnamedHere: UserDeviceAgent = { connection: null, profile: null }
  const grants = [work, unnamedHere, home, remote].map(agent => {
    const answer = authority.grant(agent, 's', 'session')
    if (!answer.ok || !('grant' in answer.result)) throw new Error('no grant')
    return [agent, answer.result.grant] as const
  })
  authority.setMode(work, 'always')
  // A grant still held is one its owner can release.
  expect(grants.map(([agent, grant]) => authority.release(DEVICE, grant, 's', agent))).toEqual([
    { ok: true, result: { released: false } },
    { ok: true, result: { released: false } },
    { ok: true, result: { released: true } },
    { ok: true, result: { released: true } },
  ])
})

test("Off stops that agent's running commands and no one else's", async () => {
  const { authority, runner } = setup()
  const a = authority.grant(work, 's1', 'session')
  const b = authority.grant(home, 's1', 'session')
  if (!a.ok || !('grant' in a.result) || !b.ok || !('grant' in b.result)) throw new Error('no grant')
  const first = authority.exec(exec(a.result.grant, 'a'), 's1', work)
  const second = authority.exec(exec(b.result.grant, 'b'), 's1', home)
  authority.setMode(work, 'off')
  expect(runner.started.map(r => r.cancelled)).toEqual([true, false])
  expect((await first).ok).toBe(true)
  authority.cancelAll()
  expect((await second).ok).toBe(true)
  expect(runner.started.map(r => r.cancelled)).toEqual([true, true])
})

test('forgetting a machine drops its settings and stops its commands', async () => {
  const { authority, runner } = setup({
    [userDeviceAgentKey(remote)]: 'always',
    [userDeviceAgentKey(work)]: 'off',
  })
  const g = authority.authorize(DEVICE, 's', remote)
  if (!g.ok || !('grant' in g.result)) throw new Error('no grant')
  const running = authority.exec(exec(g.result.grant), 's', remote)
  expect(authority.forgetMachine('box')).toEqual({ [userDeviceAgentKey(work)]: 'off' })
  expect(runner.started[0]?.cancelled).toBe(true)
  await running
  expect(await authority.exec(exec(g.result.grant, 'e2'), 's', remote)).toMatchObject({
    code: DEVICE_REFUSED,
  })
})

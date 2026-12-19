/**
 * The launch-remedy ladder (`main/launch-remedy.ts`) over generated histories: launches of one or
 * more app versions, each with a stream of signals (GPU deaths at any time, child launch
 * failures, the first window showing, a quit, or a crash that ends the launch). Bug class: the
 * old app's four ladders (`main.ts:925-1284`) each kept their own marker and could schedule two
 * relaunches for one event (`main.ts:1149`), and a runtime GPU death after boot pinned software
 * rendering for good (#131321, #141753). Checked on every history:
 * - one process relaunches at most once;
 * - a GPU death more than the grace after the first window never adds a remedy;
 * - with `HERMES_DESKTOP_DISABLE_GPU=0` no GPU remedy is ever in force;
 * - within one version remedies only grow; a new version starts with none;
 * - two launches in a row that end before a window shows add a remedy on the next start, and a
 *   launch that shows a window resets that count.
 */

import { expect, test } from 'bun:test'
import fc from 'fast-check'
import { GPU_GRACE_MS, LaunchRemedy, plan, remoteDisplayReason } from '../../main/launch-remedy.ts'
import type { LaunchFacts, RemedyRecord, Signal } from '../../main/launch-remedy.ts'

type Step = Signal | { readonly kind: 'crash' }

const signal: fc.Arbitrary<Step> = fc.oneof(
  fc.record({ kind: fc.constant('gpu-gone' as const), atMs: fc.integer({ min: 0, max: 5 * GPU_GRACE_MS }) }),
  fc.constant({ kind: 'launch-failed' as const }),
  fc.record({ kind: fc.constant('revealed' as const), atMs: fc.integer({ min: 0, max: 20_000 }) }),
  fc.constant({ kind: 'quit' as const }),
  fc.constant({ kind: 'crash' as const }),
)

const launchArb = fc.record({
  version: fc.constantFrom('1.0.0', '1.0.0', '1.1.0'),
  steps: fc.array(signal, { maxLength: 6 }),
})

const factsArb = fc.record({
  platform: fc.constantFrom<NodeJS.Platform>('linux', 'win32', 'darwin'),
  nvidia: fc.boolean(),
  gpu: fc.constantFrom<'off' | 'on' | null>(null, null, 'on', 'off'),
  remoteDisplay: fc.boolean(),
})

test('the launch-remedy ladder keeps its rules over any history', () => {
  fc.assert(
    fc.property(factsArb, fc.array(launchArb, { minLength: 1, maxLength: 8 }), (base, launches) => {
      let saved: RemedyRecord | null = null
      for (const { version, steps } of launches) {
        const facts: LaunchFacts = { ...base, version, argv: [] }
        const previous: RemedyRecord | null = saved
        const started = plan(saved, facts)
        const sameVersion = previous !== null && previous.version === version
        // Remedies only grow within a version; a new version starts clean.
        if (sameVersion) for (const r of previous.remedies) expect(started.record.remedies).toContain(r)
        else expect(started.record.remedies).toEqual([])
        // Two unrevealed launches in a row add a remedy, unless nothing is left to try.
        const untried = (['disable-gpu', 'no-sandbox'] as const).filter(
          r => !(previous?.remedies ?? []).includes(r) && (r !== 'disable-gpu' || base.gpu !== 'on'),
        )
        const due = sameVersion && previous.unrevealed >= 2 && untried.length > 0
        expect(started.reason !== null).toBe(due)
        if (base.gpu === 'on') {
          expect(started.switches.map(s => s.name)).not.toContain('disable-gpu')
          expect(started.switches.map(s => s.name)).not.toContain('use-angle')
        }
        saved = started.record
        const remedy = new LaunchRemedy(started.record, facts)
        let relaunches = 0
        let revealedAt: number | null = null
        for (const step of steps) {
          if (step.kind === 'crash') break
          const before = remedy.record.remedies.length
          const outcome = remedy.on(step)
          saved = outcome.record
          if (outcome.relaunch !== null) relaunches += 1
          if (step.kind === 'revealed') revealedAt ??= step.atMs
          if (step.kind === 'gpu-gone' && revealedAt !== null && step.atMs - revealedAt > GPU_GRACE_MS) {
            expect(outcome.record.remedies.length).toBe(before)
          }
          if (base.gpu === 'on') expect(outcome.relaunch?.remedy).not.toBe('disable-gpu')
          // A window that showed, or a quit, ends the unrevealed run.
          if (step.kind === 'revealed' || step.kind === 'quit') expect(outcome.record.unrevealed).toBe(0)
        }
        // Signals after a relaunch was asked for change nothing: one process relaunches once.
        expect(relaunches).toBeLessThanOrEqual(1)
      }
    }),
    {
      numRuns: 2000,
      examples: [
        // One event must not schedule two relaunches: a GPU death and a child launch failure together.
        [
          { platform: 'linux', nvidia: false, gpu: null, remoteDisplay: false },
          [{ version: '1.0.0', steps: [{ kind: 'gpu-gone', atMs: 100 }, { kind: 'launch-failed' }] }],
        ],
        // A GPU death long after the window showed is a runtime event, not a broken launch.
        [
          { platform: 'linux', nvidia: false, gpu: null, remoteDisplay: false },
          [
            {
              version: '1.0.0',
              steps: [
                { kind: 'revealed', atMs: 1000 },
                { kind: 'gpu-gone', atMs: 1000 + 2 * GPU_GRACE_MS },
              ],
            },
          ],
        ],
      ],
    },
  )
})

test('a remote display is named as main names it; SSH variables mean remote only on Linux (eb49b8920a)', () => {
  expect(remoteDisplayReason('linux', { SSH_CONNECTION: '10.0.0.2 5 10.0.0.1 22', DISPLAY: ':0' })).toBe(
    'ssh-session',
  )
  expect(remoteDisplayReason('darwin', { SSH_CONNECTION: '10.0.0.2 5 10.0.0.1 22' })).toBeNull()
  expect(remoteDisplayReason('win32', { SSH_TTY: '/dev/pts/1', SESSIONNAME: 'Console' })).toBeNull()
  expect(remoteDisplayReason('win32', { SSH_TTY: '/dev/pts/1', SESSIONNAME: 'RDP-Tcp#7' })).toBe(
    'rdp (SESSIONNAME=RDP-Tcp#7)',
  )
  expect(remoteDisplayReason('linux', { DISPLAY: 'localhost:10.0' })).toBe(
    'x11-forwarding (DISPLAY=localhost:10.0)',
  )
  // A local X server, and WSLg (local, GPU-accelerated).
  expect(remoteDisplayReason('linux', { DISPLAY: ':0' })).toBeNull()
  expect(
    remoteDisplayReason('linux', { DISPLAY: ':0', WAYLAND_DISPLAY: 'wayland-0', WSL_DISTRO_NAME: 'Ubuntu' }),
  ).toBeNull()
  expect(remoteDisplayReason('linux', { DISPLAY: ':10', XRDP_SESSION: '1' })).toBe('xrdp (XRDP_SESSION)')
})

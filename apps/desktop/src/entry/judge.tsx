/**
 * The judge's entry (scripts/contracts/desktop/new/target.ts): the scenario the judge put on the
 * page becomes the machine (a fake bridge) and the backend (a fake wire server), and the app runs
 * its real code against them. Pushes arrive through `__HERMES_JUDGE__.push`.
 */

import type { Push, Scenario, Settings } from '../../../../scripts/contracts/desktop/scenario'
import { memoryKeyValue } from '../core/kv'
import { fakeBridge } from '../judge/fake-bridge'
import { FakeBackend } from '../judge/fake-wire'
import { hashLocation, mount } from './root'

/* oxlint-disable no-underscore-dangle -- `__HERMES_JUDGE__` is the name the judge's contract gives */

interface JudgeGlobal {
  __HERMES_JUDGE__?: {
    push: ((event: Push) => unknown) | null
    scenario: Scenario
    settings: Settings
    /** main's value for a named random pick at the next capture (scripts/contracts/desktop/new/target.ts). */
    pick?: (site: string) => number | undefined
  }
}

const clock = (): number => Date.now()
const judge = (window as unknown as JudgeGlobal).__HERMES_JUDGE__
const root = document.getElementById('root')
if (judge !== undefined && root !== null) {
  const backend = FakeBackend.fromScenario(judge.scenario, clock)
  // A page the judge opens on main's id for a chat created earlier in the scenario (main's server
  // minted `s-new-1`; the rewrite's client minted its own) shows that chat.
  const opened = /^#\/([^/?]+)/.exec(window.location.hash)?.[1]
  if (opened !== undefined) {
    const session = decodeURIComponent(opened)
    const real = backend.resolve(session)
    if (real !== session)
      window.location.hash = window.location.hash.replace(opened, encodeURIComponent(real))
  }
  const home = judge.scenario.seed.profiles[0]?.name ?? 'default'
  judge.push = event => backend.push(event)
  void mount(root, {
    bridge: fakeBridge(judge.settings, home, judge.scenario.seed.cwd),
    kv: memoryKeyValue(),
    location: hashLocation(window),
    clock,
    pick: site => judge.pick?.(site),
    dial: profile =>
      Promise.resolve({ profile: profile ?? home, transport: backend.transportFor(profile ?? home) }),
  })
}

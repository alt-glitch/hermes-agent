/**
 * The real app's start against the real backend: spawn to first render (the app's root holds
 * anything) and to an interactive chat list (a stored chat's row is a clickable button), N runs.
 * The first launch also starts the backend; later launches find it running, as a user's second
 * launch does. Run under xvfb: `xvfb-run -a bun tests/e2e/bench-launch.ts [runs]`.
 */

import { loadavg } from 'node:os'

import { World } from './world'

const runs = Number(process.argv[2] ?? '5')
const world = await World.create([{ text: 'Seeded reply.' }])
world.seed('A chat stored before the launch')
const rows: { render: number; list: number; backendStarted: boolean }[] = []
try {
  for (let i = 0; i < runs + 1; i += 1) {
    const spawned = performance.now()
    // oxlint-disable-next-line no-await-in-loop -- launches are sequential by design
    const window = await world.launch()
    // oxlint-disable-next-line no-await-in-loop
    await window.waitFor('(document.getElementById("root")?.childElementCount ?? 0) > 0', 'render', 60_000)
    const render = performance.now() - spawned
    // oxlint-disable-next-line no-await-in-loop
    await window.waitFor(
      '[...document.querySelectorAll("button")].some(b => b.textContent.trim() === "A chat stored before the launch")',
      'the list',
      60_000,
    )
    rows.push({ render, list: performance.now() - spawned, backendStarted: i === 0 })
    window.close()
    window.process?.kill('SIGKILL')
    // oxlint-disable-next-line no-await-in-loop
    await Bun.sleep(500)
  }
} finally {
  world.close()
}
const warm = rows.slice(1)
const median = (xs: number[]): number => xs.toSorted((a, b) => a - b)[Math.floor(xs.length / 2)] ?? -1
const show = (name: string, xs: number[]): string =>
  `${name}: median ${median(xs).toFixed(0)} ms (${Math.min(...xs).toFixed(0)}-${Math.max(...xs).toFixed(0)})`
console.log(
  `load ${loadavg()
    .map(n => n.toFixed(1))
    .join(' ')}`,
)
console.log(
  `first launch (starts the backend): render ${rows[0]?.render.toFixed(0)} ms, list ${rows[0]?.list.toFixed(0)} ms`,
)
console.log(
  show(
    'render',
    warm.map(r => r.render),
  ),
)
console.log(
  show(
    'list',
    warm.map(r => r.list),
  ),
)
console.log(JSON.stringify(rows))

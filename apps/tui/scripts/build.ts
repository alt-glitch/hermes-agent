/**
 * Bundles the terminal UI into `dist/hermes-tui.js`: one ESM file for Node 22+ (Bun runs it too),
 * minified, with `@hermes/wire` inlined, so a cold start loads one module.
 */

import { rmSync } from 'node:fs'
import { join } from 'node:path'
import { createSolidTransformPlugin } from '@opentui/solid/bun-plugin'
import type { BunPlugin } from 'bun'

const root = join(import.meta.dir, '..')
const out = join(root, 'dist')
rmSync(join(out, 'hermes-tui.js'), { force: true })

/**
 * One Solid runtime: @opentui/solid imports `solid-js/dist/solid.js` by path, so the app's own `solid-js`
 * (whose `node` condition is the server build) must resolve to that very file, or the bundle carries two
 * runtimes and a signal set by the app never reaches the views.
 */
const oneSolid: BunPlugin = {
  name: 'one-solid-runtime',
  setup(build) {
    build.onResolve({ filter: /^solid-js$/ }, () => ({
      path: Bun.resolveSync('solid-js/dist/solid.js', root),
    }))
    build.onResolve({ filter: /^solid-js\/store$/ }, () => ({
      path: Bun.resolveSync('solid-js/store/dist/store.js', root),
    }))
  },
}

const version = process.env['HERMES_TUI_VERSION'] ?? '0.0.0'
const result = await Bun.build({
  entrypoints: [join(root, 'src', 'entry.ts')],
  outdir: out,
  naming: { entry: 'hermes-tui.js' },
  target: 'node',
  format: 'esm',
  minify: true,
  define: { HERMES_TUI_BUILD: JSON.stringify(version) },
})
if (!result.success) {
  for (const log of result.logs) process.stderr.write(`${log.message}\n`)
  process.exit(1)
}
const size = (await Bun.file(join(out, 'hermes-tui.js')).arrayBuffer()).byteLength
process.stdout.write(`built dist/hermes-tui.js (${(size / 1024).toFixed(0)} KB)\n`)

// The new terminal UI (bare `hermes` from MP7 on): OpenTUI stays a package next to the bundle, since
// its native library is found through its platform package. Run with `node --experimental-ffi`.
// Its views around the transcript are Solid components: @opentui/solid's transform compiles the .tsx
// and points solid-js at its client build (the `node` condition would pick the server one).
const next = await Bun.build({
  entrypoints: [join(root, 'src', 'main.ts')],
  outdir: out,
  naming: { entry: 'hermes-terminal.js' },
  target: 'node',
  format: 'esm',
  minify: true,
  external: ['@opentui/core', '@opentui/core/*'],
  plugins: [oneSolid, createSolidTransformPlugin()],
  define: { HERMES_TUI_BUILD: JSON.stringify(version) },
})
if (!next.success) {
  for (const log of next.logs) process.stderr.write(`${log.message}\n`)
  process.exit(1)
}
const nextSize = (await Bun.file(join(out, 'hermes-terminal.js')).arrayBuffer()).byteLength
process.stdout.write(`built dist/hermes-terminal.js (${(nextSize / 1024).toFixed(0)} KB)\n`)

/**
 * Bundles the terminal UI into `dist/hermes-terminal.js`: one minified ESM file with `@hermes/wire`
 * and the Solid views inlined, so a cold start loads one module; OpenTUI stays a package beside it,
 * since its native library is found through its platform package. Run with `node --experimental-ffi`.
 * (`scripts/package.mjs` builds the same bundle for `hermes pm install`, with Node and rolldown.)
 */

import { rmSync } from 'node:fs'
import { join } from 'node:path'
import { createSolidTransformPlugin } from '@opentui/solid/bun-plugin'
import type { BunPlugin } from 'bun'

const root = join(import.meta.dir, '..')
const out = join(root, 'dist')
// The earlier bundle, gone with its sources: an old build left in dist/ is not run by mistake.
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
// The views around the transcript are Solid components: @opentui/solid's transform compiles the .tsx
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

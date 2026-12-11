/**
 * Bundles the terminal UI into `dist/hermes-tui.js`: one ESM file for Node 22+ (Bun runs it too),
 * minified, with `@hermes/wire` inlined, so a cold start loads one module.
 */

import { rmSync } from 'node:fs'
import { join } from 'node:path'

const root = join(import.meta.dir, '..')
const out = join(root, 'dist')
rmSync(join(out, 'hermes-tui.js'), { force: true })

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
const next = await Bun.build({
  entrypoints: [join(root, 'src', 'main.ts')],
  outdir: out,
  naming: { entry: 'hermes-terminal.js' },
  target: 'node',
  format: 'esm',
  minify: true,
  external: ['@opentui/core'],
  define: { HERMES_TUI_BUILD: JSON.stringify(version) },
})
if (!next.success) {
  for (const log of next.logs) process.stderr.write(`${log.message}\n`)
  process.exit(1)
}
const nextSize = (await Bun.file(join(out, 'hermes-terminal.js')).arrayBuffer()).byteLength
process.stdout.write(`built dist/hermes-terminal.js (${(nextSize / 1024).toFixed(0)} KB)\n`)

/**
 * Bundles the main process (ESM, `dist/main.js`) and the preload (CommonJS, `dist/preload.cjs`,
 * because sandboxed preloads cannot load modules). `electron` stays external; everything else,
 * including `@hermes/desktop-ipc`, is inlined. `--identity <json>` bakes a product identity in.
 */

import { rmSync } from 'node:fs'
import { join } from 'node:path'

const root = join(import.meta.dir, '..')
const out = join(root, 'dist')
const identityArg = process.argv.indexOf('--identity')
const identity = identityArg > 0 ? process.argv[identityArg + 1] : undefined
const define = identity === undefined ? {} : { __HERMES_IDENTITY__: identity }

rmSync(join(out, 'main.js'), { force: true })
rmSync(join(out, 'preload.cjs'), { force: true })

const builds = await Promise.all([
  Bun.build({
    entrypoints: [join(root, 'main', 'entry.ts')],
    outdir: out,
    naming: { entry: 'main.js', chunk: 'chunks/[name]-[hash].js' },
    target: 'node',
    format: 'esm',
    splitting: true,
    external: ['electron'],
    define,
    minify: { syntax: true, whitespace: false, identifiers: false },
  }),
  Bun.build({
    entrypoints: [join(root, 'preload', 'index.ts')],
    outdir: out,
    naming: { entry: 'preload.cjs' },
    target: 'node',
    format: 'cjs',
    external: ['electron'],
  }),
])

for (const build of builds) {
  if (!build.success) {
    for (const message of build.logs) process.stderr.write(`${String(message)}\n`)
    process.exit(1)
  }
}
for (const build of builds) {
  for (const output of build.outputs) {
    process.stdout.write(`${output.path.replace(`${root}/`, '')}  ${output.size} B\n`)
  }
}

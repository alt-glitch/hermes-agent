/**
 * Bundles the main process (ESM, `dist/main.js`), the preloads (CommonJS, `dist/preload.cjs` for
 * our pages and `dist/guest.cjs` for in-app browser guests, because sandboxed preloads cannot
 * load modules) and the terminal host (CommonJS,
 * `dist/pty-host.cjs`, an Electron utility process). `electron` stays external; everything else,
 * including `@hermes/desktop-ipc`, is inlined. `--identity <json>` bakes a product identity in.
 *
 * node-pty is native, so it is staged instead of bundled: its JavaScript and, per target, its
 * binding as `dist/native/node-pty/prebuilds/<platform>-<arch>/` (node-pty looks there). macOS
 * and Windows (x64, arm64) come with node-pty's own prebuilds; Linux has none, so the binding
 * compiled at install (`build/Release`) is staged for this machine's platform and architecture,
 * and a Linux build for another architecture must run on that architecture. `dist/**` is
 * unpacked from the asar archive (`packaging/config.ts`), as native code cannot load from it.
 */

import { chmodSync, cpSync, existsSync, mkdirSync, readdirSync, rmSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'

const root = join(import.meta.dir, '..')
const out = join(root, 'dist')
const identityArg = process.argv.indexOf('--identity')
const identity = identityArg > 0 ? process.argv[identityArg + 1] : undefined
const define = identity === undefined ? {} : { __HERMES_IDENTITY__: identity }

rmSync(join(out, 'main.js'), { force: true })
rmSync(join(out, 'preload.cjs'), { force: true })
rmSync(join(out, 'guest.cjs'), { force: true })
rmSync(join(out, 'pty-host.cjs'), { force: true })
rmSync(join(out, 'native'), { recursive: true, force: true })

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
  Bun.build({
    entrypoints: [join(root, 'preload', 'guest.ts')],
    outdir: out,
    naming: { entry: 'guest.cjs' },
    target: 'node',
    format: 'cjs',
    external: ['electron'],
  }),
  Bun.build({
    entrypoints: [join(root, 'main', 'workspace', 'pty-host.ts')],
    outdir: out,
    naming: { entry: 'pty-host.cjs' },
    target: 'node',
    format: 'cjs',
    external: ['node-pty'],
  }),
])

for (const build of builds) {
  if (!build.success) {
    for (const message of build.logs) process.stderr.write(`${Bun.inspect(message)}\n`)
    process.exit(1)
  }
}
stageNodePty(join(out, 'native', 'node-pty'))

/** node-pty's runtime files: its compiled JavaScript, and one binding folder per target. */
function stageNodePty(into: string): void {
  const source = dirname(createRequire(join(root, 'package.json')).resolve('node-pty/package.json'))
  mkdirSync(into, { recursive: true })
  cpSync(join(source, 'package.json'), join(into, 'package.json'))
  cpSync(join(source, 'lib'), join(into, 'lib'), {
    recursive: true,
    filter: path => !path.endsWith('.map') && !path.endsWith('.test.js'),
  })
  const prebuilds = join(source, 'prebuilds')
  if (existsSync(prebuilds)) cpSync(prebuilds, join(into, 'prebuilds'), { recursive: true })
  const compiled = join(source, 'build', 'Release')
  if (existsSync(join(compiled, 'pty.node'))) {
    const target = join(into, 'prebuilds', `${process.platform}-${process.arch}`)
    mkdirSync(target, { recursive: true })
    for (const name of readdirSync(compiled).filter(n => n.endsWith('.node') || n === 'spawn-helper')) {
      cpSync(join(compiled, name), join(target, name))
    }
  }
  // The published macOS spawn-helper lacks its executable bit; without it the first terminal fails.
  for (const target of existsSync(join(into, 'prebuilds')) ? readdirSync(join(into, 'prebuilds')) : []) {
    const helper = join(into, 'prebuilds', target, 'spawn-helper')
    if (existsSync(helper)) chmodSync(helper, 0o755)
  }
}

for (const build of builds) {
  for (const output of build.outputs) {
    process.stdout.write(`${output.path.replace(`${root}/`, '')}  ${output.size} B\n`)
  }
}

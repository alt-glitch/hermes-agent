// Build the two production entry points with the same Node and pnpm used by pm.
// OpenTUI loads a platform library and assets relative to its own package. Copy
// its installed dependency closure without workspace links or absolute junctions.
import { cpSync, existsSync, mkdirSync, readFileSync, realpathSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join, resolve, sep } from 'node:path'
import { build } from 'rolldown'

const root = realpathSync(join(import.meta.dirname, '../../..'))
const out = resolve(process.argv[2])
mkdirSync(out)
writeFileSync(join(out, 'package.json'), '{"private":true,"type":"module"}\n')
await Promise.all(
  [
    ['main', 'hermes-terminal'],
    ['entry', 'hermes-tui'],
  ].map(([entry, file]) =>
    build({
      input: join(root, 'apps/tui/src', entry + '.ts'),
      platform: 'node',
      external: ['@opentui/core'],
      output: { file: join(out, file + '.js'), format: 'esm', minify: true, codeSplitting: false },
    }),
  ),
)

const copied = new Map()
function include(parent, name, optional = false) {
  if (!/^(@[a-z0-9_-]+\/)?[a-z0-9_][a-z0-9_.-]*$/i.test(name)) {
    throw new Error('Unexpected dependency name ' + name)
  }
  const require = createRequire(join(parent, 'package.json'))
  const dir = require.resolve
    .paths(name)
    ?.find(path => path.startsWith(root + sep) && existsSync(join(path, name, 'package.json')))
  if (!dir && optional) return
  if (!dir) throw new Error('Missing dependency ' + name)
  const source = realpathSync(join(dir, name))
  if (!source.startsWith(root + sep)) throw new Error('External dependency ' + name)
  if (copied.get(name) === source) return
  if (copied.has(name)) throw new Error('Conflicting runtime dependency ' + name)
  copied.set(name, source)
  const pkg = JSON.parse(readFileSync(join(source, 'package.json'), 'utf8'))
  cpSync(source, join(out, 'node_modules', name), { recursive: true })
  for (const dep of Object.keys(pkg.dependencies ?? {})) include(source, dep)
  for (const dep of Object.keys(pkg.peerDependencies ?? {})) {
    include(source, dep, pkg.peerDependenciesMeta?.[dep]?.optional === true)
  }
  for (const dep of Object.keys(pkg.optionalDependencies ?? {})) include(source, dep, true)
}

include(join(root, 'apps/tui'), '@opentui/core')

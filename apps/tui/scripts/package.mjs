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

/** @type {Map<string, string>} */
const copied = new Map()
/**
 * Copy one installed package and, recursively, what it depends on.
 * @param {string} parent
 * @param {string} name
 * @param {boolean} [optional]
 */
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
  /** @type {unknown} */
  const parsed = JSON.parse(readFileSync(join(source, 'package.json'), 'utf8'))
  const pkg = record(parsed)
  cpSync(source, join(out, 'node_modules', name), { recursive: true })
  for (const dep of Object.keys(record(pkg.dependencies))) include(source, dep)
  const meta = record(pkg.peerDependenciesMeta)
  for (const dep of Object.keys(record(pkg.peerDependencies))) {
    include(source, dep, record(meta[dep]).optional === true)
  }
  for (const dep of Object.keys(record(pkg.optionalDependencies))) include(source, dep, true)
}

/**
 * A package.json field read as an object: anything else (absent, a string, an array) reads as empty.
 * @param {unknown} value
 * @returns {Record<string, unknown>}
 */
function record(value) {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return {}
  return Object.fromEntries(Object.entries(value))
}

include(join(root, 'apps/tui'), '@opentui/core')

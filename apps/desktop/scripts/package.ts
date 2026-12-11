/**
 * Packages the app: bundles main and preload with the build's identity baked in, writes the
 * install stamp and the electron-builder config for this build, then runs electron-builder.
 *
 * Usage: bun scripts/package.ts [--stand-in-renderer] [electron-builder args, e.g. --linux --dir]
 * The renderer must already be built into dist/renderer (the desktop-ui package's build);
 * `--stand-in-renderer` packages the e2e stand-in page instead, for a smoke test of the shell.
 */

import { spawnSync } from 'node:child_process'
import { cpSync, existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { s } from '@hermes/desktop-ipc'
import { builderConfig, updateMechanism } from '../packaging/config.ts'
import { channels } from '@hermes/desktop-ipc'
import { feedBaseUrl } from '../packaging/feed.ts'
import { buildIdentity } from '../packaging/identity.ts'

const root = join(import.meta.dir, '..')
const args = process.argv.slice(2)
const standIn = args.includes('--stand-in-renderer')
const builderArgs = args.filter(arg => arg !== '--stand-in-renderer')
const env = process.env
const identity = buildIdentity(env)
const pkg = s.parseJsonText(
  s.looseObject({ devDependencies: s.record(s.string()) }),
  readFileSync(join(root, 'package.json'), 'utf8'),
)
if (!pkg.ok) throw new Error(`package.json: ${pkg.error}`)
const electronVersion = pkg.value.devDependencies['electron'] ?? ''
const commitBuild = /^[a-f0-9]{40}$/.test(env['HERMES_BUILD_COMMIT'] ?? '')
const tagVersion = /-v(\d+\.\d+\.\d+.*)$/.exec(env['HERMES_PAYLOAD_TAG'] ?? '')?.[1] ?? null
const version = env['HERMES_PAYLOAD_VERSION'] ?? tagVersion

const run = (command: string, argv: readonly string[]): void => {
  const result = spawnSync(command, argv, { cwd: root, stdio: 'inherit', env })
  if (result.status !== 0) process.exit(result.status ?? 1)
}

const feedBase = feedBaseUrl(env['CLOUDFLARE_R2_PUBLIC_URL'])
const runtimeIdentity = {
  displayName: identity.displayName,
  appId: identity.appId,
  userDataName: identity.userDataName,
  channel: identity.channel,
  feedBase,
  light: identity.variant === 'light',
  msix: { identityName: identity.msixIdentityName, applicationId: identity.appNamePascal },
}
run(process.execPath, [
  '--no-install',
  join(root, 'scripts', 'build.ts'),
  '--identity',
  JSON.stringify(runtimeIdentity),
])

if (standIn) {
  mkdirSync(join(root, 'dist', 'renderer'), { recursive: true })
  cpSync(join(root, 'tests', 'e2e', 'fixture', 'index.html'), join(root, 'dist', 'renderer', 'index.html'))
  const pushes = Object.entries(channels).flatMap(([name, row]) => (row.kind === 'push' ? [name] : []))
  writeFileSync(
    join(root, 'dist', 'renderer', 'pushes.js'),
    `window.PUSH_CHANNELS = ${JSON.stringify(pushes)}\n`,
  )
}
if (!existsSync(join(root, 'dist', 'renderer', 'index.html'))) {
  process.stderr.write(
    'dist/renderer/index.html is missing: build the renderer first, or pass --stand-in-renderer\n',
  )
  process.exit(1)
}

mkdirSync(join(root, 'build'), { recursive: true })
const commit = spawnSync('git', ['rev-parse', 'HEAD'], { cwd: root, encoding: 'utf8' }).stdout.trim()
writeFileSync(
  join(root, 'build', 'install-stamp.json'),
  `${JSON.stringify(
    {
      schemaVersion: 1,
      commit,
      builtAt: new Date().toISOString(),
      source: commitBuild ? 'commit-build' : 'build',
      displayVersion: version,
      payload: identity.variant === 'store' ? 'bundled' : identity.variant || 'bootstrap',
      distribution: 'desktop-app',
      updateMechanism: updateMechanism(identity, process.platform, commitBuild),
      tag: env['HERMES_PAYLOAD_TAG'] ?? null,
    },
    null,
    2,
  )}\n`,
)
const config = builderConfig({
  identity,
  electronVersion,
  feedBase,
  artifactVersion: version === null ? null : version.replaceAll('+', '_'),
  macSigning: env['CSC_LINK'] !== undefined || env['CSC_NAME'] !== undefined,
})
if (version !== null) Object.assign(config.extraMetadata ?? {}, { version })
const configPath = join(root, 'build', 'builder.json')
writeFileSync(configPath, `${JSON.stringify(config, null, 2)}\n`)
run(join(root, 'node_modules', '.bin', 'electron-builder'), [
  '--config',
  configPath,
  '--publish',
  'never',
  ...builderArgs,
])

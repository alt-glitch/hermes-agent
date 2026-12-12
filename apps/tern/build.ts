// Distribute one Node module so offline installs use the exact same frontend. Build only from
// the locked workspace. The --check mode used by just check never touches the release files.
import { join } from 'node:path'

const root = join(import.meta.dir, '../../plugins/hermes-tern')
const check = process.argv[2] === '--check'
const outdir = (!check && process.argv[2]) || join(root, 'frontend/dist')
const license = (await Bun.file(join(root, 'LICENSE')).text()).trim().replaceAll('\r\n', '\n')
const banner =
  '/*! @stencil-hq/tern 0.2.0 · https://github.com/stencil-hq/tern-sdk\n' +
  'Copyright (c) 2026 Stencil Labs, Inc.\n\nHermes and hermes-tern\n' +
  license +
  '\n*/'
const result = await Bun.build({
  entrypoints: [join(import.meta.dir, 'src/entry.ts')],
  target: 'node',
  format: 'esm',
  minify: true,
  jsx: { importSource: '@stencil-hq/tern' },
  banner,
})
const entry = result.outputs[0]
if (!result.success || !entry) throw new AggregateError(result.logs, 'Building hermes-tern failed')

async function emit(name: string, contents: string) {
  const output = Bun.file(join(outdir, name))
  if (!check) {
    await Bun.write(output, contents)
  } else if (!(await output.exists()) || (await output.text()) !== contents) {
    throw new Error(name + ' differs from source. Rebuild with bun --no-install apps/tern/build.ts')
  }
}
await emit('entry.js', await entry.text())
await emit('package.json', '{"type":"module"}\n')

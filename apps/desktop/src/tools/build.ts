#!/usr/bin/env bun
/**
 * Build the renderer with Bun's bundler: `entry/index.html` (the app) into
 * `apps/desktop/dist/renderer/`, with relative asset paths so main can load it from `file://`.
 *
 *   bun tools/build.ts                      production build
 *   bun tools/build.ts --judge --outdir D   also `judge.html`, the judge's entry, into D
 *   bun tools/build.ts --dev                React's development build, unminified (readable errors)
 */

import { rm } from 'node:fs/promises'
import { join, resolve } from 'node:path'

const args = process.argv.slice(2)
const flag = (name: string): string | null => {
  const at = args.indexOf(name)
  return at === -1 ? null : (args[at + 1] ?? null)
}

const here = import.meta.dir
const outdir = resolve(flag('--outdir') ?? join(here, '../../dist/renderer'))
const judge = args.includes('--judge')
const dev = args.includes('--dev')
const entries = [join(here, '../entry/index.html'), ...(judge ? [join(here, '../entry/judge.html')] : [])]

await rm(outdir, { recursive: true, force: true })
const started = performance.now()
const result = await Bun.build({
  entrypoints: entries,
  outdir,
  target: 'browser',
  minify: !dev,
  splitting: true,
  sourcemap: dev ? 'inline' : 'none',
  define: { 'process.env.NODE_ENV': dev ? '"development"' : '"production"' },
})
for (const log of result.logs) process.stderr.write(`${String(log)}\n`)
if (!result.success) process.exit(1)
const bytes = result.outputs.reduce((sum, output) => sum + output.size, 0)
process.stdout.write(
  `renderer: ${result.outputs.length} files, ${(bytes / 1024).toFixed(0)} KiB, ${(performance.now() - started).toFixed(0)} ms -> ${outdir}\n`,
)

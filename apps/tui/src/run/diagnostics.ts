/**
 * The terminal's own memory, as main's Ink TUI reports it (`ui-tui/src/lib/memory.ts`, `/mem` and `/heapdump`):
 * live V8 and process numbers, and a heap snapshot with a JSON sidecar written where `HERMES_HEAPDUMP_DIR` says
 * (else `<home>/heapdumps`), the folder kept under `HERMES_HEAPDUMP_MAX_BYTES` (2 GiB) oldest first.
 */

import { createWriteStream } from 'node:fs'
import { mkdir, readdir, rm, stat, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { pipeline } from 'node:stream/promises'
import { getHeapSnapshot, getHeapSpaceStatistics, getHeapStatistics } from 'node:v8'
import type { Strings } from '../strings'

const UNITS = ['B', 'KB', 'MB', 'GB', 'TB']

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0B'
  const exp = Math.min(UNITS.length - 1, Math.floor(Math.log10(bytes) / 3))
  const value = bytes / 1024 ** exp
  return `${value >= 100 ? value.toFixed(0) : value.toFixed(1)}${UNITS[exp]}`
}

/** `/mem`: a titled block of label and value rows. */
export function memoryReport(s: Strings): string {
  const { arrayBuffers, external, heapTotal, heapUsed, rss } = process.memoryUsage()
  const rows: [string, string][] = [
    [s.t('slashCmd.debug.mem.heapUsed'), formatBytes(heapUsed)],
    [s.t('slashCmd.debug.mem.heapTotal'), formatBytes(heapTotal)],
    [s.t('slashCmd.debug.mem.external'), formatBytes(external)],
    [s.t('slashCmd.debug.mem.arrayBuffers'), formatBytes(arrayBuffers)],
    [s.t('slashCmd.debug.mem.rss'), formatBytes(rss)],
    [s.t('slashCmd.debug.mem.uptime'), s.t('slashCmd.debug.mem.seconds', process.uptime().toFixed(0))],
  ]
  const width = Math.max(...rows.map(([label]) => label.length)) + 2
  return [s.t('slashCmd.debug.mem.panelTitle'), ...rows.map(([l, v]) => `  ${l.padEnd(width)}${v}`)].join(
    '\n',
  )
}

export type HeapDump =
  | { readonly ok: true; readonly heapPath: string; readonly diagPath: string }
  | { readonly ok: false; readonly error: string }

/** `/heapdump`: the sidecar first (a snapshot of a huge heap can fail), then the snapshot. */
export async function heapDump(dir: string, maxBytes: number): Promise<HeapDump> {
  try {
    await mkdir(dir, { recursive: true })
    const base = `hermes-${new Date().toISOString().replace(/[:.]/g, '-')}-${process.pid}-manual`
    const heapPath = join(dir, `${base}.heapsnapshot`)
    const diagPath = join(dir, `${base}.diagnostics.json`)
    await writeFile(diagPath, JSON.stringify(diagnostics(), null, 2), { mode: 0o600 })
    await pipeline(getHeapSnapshot(), createWriteStream(heapPath, { mode: 0o600 }))
    await prune(dir, maxBytes)
    return { ok: true, heapPath, diagPath }
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.message : String(error) }
  }
}

function diagnostics() {
  const usage = process.memoryUsage()
  const heap = getHeapStatistics()
  const resources = process.resourceUsage()
  return {
    trigger: 'manual',
    timestamp: new Date().toISOString(),
    nodeVersion: process.version,
    platform: process.platform,
    uptimeSeconds: process.uptime(),
    memoryUsage: usage,
    nativeMemory: usage.rss - usage.heapUsed,
    resourceUsage: {
      maxRSS: resources.maxRSS * 1024,
      userCPUTime: resources.userCPUTime,
      systemCPUTime: resources.systemCPUTime,
    },
    v8HeapStats: {
      heapSizeLimit: heap.heap_size_limit,
      mallocedMemory: heap.malloced_memory,
      peakMallocedMemory: heap.peak_malloced_memory,
      nativeContexts: heap.number_of_native_contexts,
      detachedContexts: heap.number_of_detached_contexts,
    },
    v8HeapSpaces: getHeapSpaceStatistics().map(space => ({
      name: space.space_name,
      size: space.space_size,
      used: space.space_used_size,
      available: space.space_available_size,
    })),
  }
}

/** Oldest first until the folder fits; the newest file always stays. */
async function prune(dir: string, maxBytes: number): Promise<void> {
  const files = await Promise.all(
    (await readdir(dir)).map(async name => ({ path: join(dir, name), info: await stat(join(dir, name)) })),
  )
  const sorted = files.filter(f => f.info.isFile()).toSorted((a, b) => b.info.mtimeMs - a.info.mtimeMs)
  let total = 0
  const extra = sorted.filter((f, i) => (total += f.info.size) > maxBytes && i > 0)
  await Promise.all(extra.map(f => rm(f.path, { force: true })))
}

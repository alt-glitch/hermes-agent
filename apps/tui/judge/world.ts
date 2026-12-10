/**
 * The world a scenario runs in: a fresh `HERMES_HOME` whose config names the scripted model, a
 * working directory, and `tests/e2e/fake_provider.py` serving the script. Both targets run in the
 * same directories (one after the other), so paths the UI prints are equal on both sides.
 */

/* oxlint-disable no-await-in-loop -- the judge drives one program, one step after another */

import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

export const REPO = join(import.meta.dir, '..', '..', '..')
const FAKE_PROVIDER = join(REPO, 'tests', 'e2e', 'fake_provider.py')

/** Where runs live. Paths appear on screen, so captures and checks must use the same root. */
export const JUDGE_ROOT = process.env['HERMES_TUI_JUDGE_ROOT'] ?? '/home/dev/workspaces/_refs/tmp/tj'

export interface World {
  readonly root: string
  readonly home: string
  readonly work: string
  readonly port: number
  readonly requests: string
  close(): Promise<void>
}

const ANSWERED_TELEMETRY =
  'telemetry:\n  shared_metrics:\n    enabled: false\n    send: false\n    offer_version: 2\n'

export async function makeWorld(name: string, model: readonly unknown[], config: string): Promise<World> {
  const root = join(JUDGE_ROOT, name)
  await stopHolders(root)
  rmSync(root, { recursive: true, force: true })
  const home = join(root, 'home')
  const work = join(root, 'work')
  mkdirSync(home, { recursive: true })
  mkdirSync(work, { recursive: true })
  const script = join(root, 'model.json')
  const requests = join(root, 'requests.jsonl')
  writeFileSync(script, JSON.stringify(model))
  const provider = Bun.spawn(['python3', '-I', FAKE_PROVIDER, '--script', script, '--log', requests], {
    stdout: 'pipe',
    stderr: 'ignore',
  })
  const port = await readPort(provider.stdout)
  writeFileSync(
    join(home, 'config.yaml'),
    `model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:${port}/v1\n${ANSWERED_TELEMETRY}${config}`,
  )
  writeFileSync(join(home, '.env'), 'OPENAI_API_KEY=sk-fake-key-for-tests\n')
  return {
    root,
    home,
    work,
    port,
    requests,
    async close() {
      provider.kill()
      await provider.exited
      await stopHolders(root)
    },
  }
}

async function readPort(stream: ReadableStream<Uint8Array>): Promise<number> {
  const reader = stream.getReader()
  let text = ''
  while (!text.includes('\n')) {
    const { value, done } = await reader.read()
    if (done) throw new Error('fake provider exited before printing its port')
    text += new TextDecoder().decode(value)
  }
  reader.releaseLock()
  const parsed: unknown = JSON.parse(text.split('\n')[0] ?? '')
  if (
    typeof parsed !== 'object' ||
    parsed === null ||
    !('port' in parsed) ||
    typeof parsed.port !== 'number'
  ) {
    throw new Error(`fake provider printed ${text}`)
  }
  return parsed.port
}

/** Processes whose HERMES_HOME lies under `root` (main starts a gateway daemon per home). */
function holders(root: string): number[] {
  const marker = `HERMES_HOME=${root}`
  const found: number[] = []
  for (const entry of readdirSync('/proc')) {
    if (!/^\d+$/.test(entry) || Number(entry) === process.pid) continue
    try {
      const environ = readFileSync(`/proc/${entry}/environ`, 'latin1')
      if (environ.split('\0').some(pair => pair.startsWith(marker))) found.push(Number(entry))
    } catch {
      // gone, or not ours to read
    }
  }
  return found
}

export async function stopHolders(root: string): Promise<void> {
  if (!existsSync(root)) return
  for (const signal of ['SIGTERM', 'SIGKILL'] as const) {
    for (const pid of holders(root)) {
      try {
        process.kill(pid, signal)
      } catch {
        // already gone
      }
    }
    const deadline = Date.now() + 10_000
    while (holders(root).length > 0 && Date.now() < deadline) await Bun.sleep(200)
  }
}

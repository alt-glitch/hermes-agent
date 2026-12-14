/**
 * The terminal UI as `hermes pm install` ships it: `scripts/package.mjs` (Node and rolldown, not
 * Bun) bundles it with OpenTUI beside it, and that bundle must load under Node, mount its Solid
 * views and hold a conversation against the real backend. (A bundle that kept the views' JSX failed
 * to load at all: `SyntaxError: Unexpected token '<'`, from MP4's Solid views until the fix.)
 */

import { afterAll, expect, test } from 'bun:test'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { launchFor } from '../../judge/targets'
import { Pty } from '../../judge/terminal'
import { makeWorld, REPO } from '../../judge/world'

const scratch = mkdtempSync(join(tmpdir(), 'hermes-tui-package-'))
afterAll(() => rmSync(scratch, { recursive: true, force: true }))

test('the packaged bundle loads under Node, draws its views and answers a message', async () => {
  const out = join(scratch, 'out')
  const built = Bun.spawnSync(['node', join(REPO, 'apps', 'tui', 'scripts', 'package.mjs'), out], {
    stdout: 'pipe',
    stderr: 'pipe',
  })
  expect(built.stderr.toString()).toBe('')
  expect(built.exitCode).toBe(0)
  const bundle = join(out, 'hermes-terminal.js')
  expect(readFileSync(bundle, 'utf8').match(/solid-proxy/g)).toHaveLength(1)
  const world = await makeWorld('it-package', [{ text: 'Packaged answer.' }], '')
  const pty = new Pty({
    ...launchFor('new', world, [], [100, 30]),
    argv: ['node', '--experimental-ffi', '--no-warnings', bundle],
  })
  try {
    const text = async () => (await pty.screen()).text.join('\n')
    const until = async (wanted: string) => {
      const deadline = Date.now() + 30_000
      while (!(await text()).includes(wanted)) {
        if (Date.now() > deadline) throw new Error(`timed out waiting for ${wanted}:\n${await text()}`)
        await Bun.sleep(50)
      }
    }
    await until('● ')
    for (const ch of 'hello\r') pty.write(ch)
    await until('Packaged answer.')
    // The quick help is a Solid view: it draws only if the views were compiled.
    pty.write('?')
    await until('Ctrl+C')
  } finally {
    await pty.stop()
    await world.close()
  }
}, 120_000)

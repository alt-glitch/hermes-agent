/** Capture the external TUI argv. The gateway and shell script run, the user's actual terminal stays closed. */
import { Database } from 'bun:sqlite'
import { afterEach, expect, test } from 'bun:test'
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { guard } from './conversation.e2e.test'
import { HERMES, until, World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

for (const shell of ['classic', 'portal'] as const) {
  test.skipIf(process.platform !== 'linux')(
    `${shell}: resume the selected local chat in the native terminal`,
    async () => {
      const w = await World.create([{ text: 'See you there.' }])
      world = w
      w.seed('Continue in my terminal')
      const folder = join(w.dir, "project ' folder")
      const bin = join(w.dir, "user's bin")
      const capture = join(w.dir, 'opened')
      mkdirSync(folder)
      mkdirSync(bin)
      const db = new Database(join(w.home, 'state.db'))
      const row = db.query<{ id: string }, []>('SELECT id FROM sessions WHERE rowid=1').get()
      if (!row) throw new Error('No session to resume')
      db.run('UPDATE sessions SET cwd=?', [folder])
      db.close()
      const hermes = join(bin, 'hermes')
      writeFileSync(
        join(bin, 'x-terminal-emulator'),
        '#!/bin/sh\n[ "$1" = -e ] || exit 2\nshift\nexec "$@"\n',
        { mode: 0o700 },
      )
      writeFileSync(
        hermes,
        `#!/bin/sh
if [ "$3" = "--tui" ]; then
  printf "%s\\0" "$HERMES_HOME" "$PWD" "$@" > "$TEST_TERMINAL_CAPTURE"
  exit 0
fi
exec "$REAL_HERMES" "$@"
`,
        { mode: 0o700 },
      )
      const window = await w.launch({
        env: {
          PATH: bin + ':' + (process.env['PATH'] ?? ''),
          HERMES_DESKTOP_HERMES: hermes,
          REAL_HERMES: HERMES,
          TEST_TERMINAL_CAPTURE: capture,
        },
        prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
      })
      await guard(w, window, `resume-terminal-${shell}`, async () => {
        const title =
          "[...document.querySelectorAll('.classic-session-title,.portal-chat-row-main')].find(e=>e.innerText.trim()==='Continue in my terminal')"
        await window.waitFor(`!!(${title})`, 'the stored chat')
        await window.eval(
          `(${title}).dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true,button:2}))`,
        )
        const item =
          "[...document.querySelectorAll('[role=menuitem]')].find(e=>e.innerText.trim()==='Open in terminal')"
        await window.waitFor(`!!(${item})`, 'the terminal action')
        await window.eval(`(${item}).click()`)
        await until(
          async () => (existsSync(capture) && readFileSync(capture).length ? true : null),
          8000,
          'the external launcher',
        )
        expect(readFileSync(capture, 'utf8').split('\0')).toEqual([
          w.home,
          folder,
          '--profile',
          'default',
          '--tui',
          '--resume',
          row.id,
          '',
        ])
        expect(readdirSync(join(w.userData, 'open-in-terminal'))).toEqual([])
      })
    },
    120000,
  )
}

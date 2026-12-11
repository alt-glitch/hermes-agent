/**
 * Dictation end to end in the real app, both shells: the mic records (Chromium's fake microphone),
 * Stop sends the take to `voice.transcribe` on the real backend, whose speech-to-text is a command
 * provider here, and the words land in the composer; Enter sends them.
 */

import { afterEach, expect, test } from 'bun:test'
import { appendFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { World } from './world'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'
const FAKE_MIC = ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream']

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: dictate into the composer and send`, async () => {
    const w = await World.create([{ text: 'Lights are on.' }], { aux: 'Dictated' })
    world = w
    appendFileSync(
      join(w.home, 'config.yaml'),
      'stt:\n  provider: fakestt\n  providers:\n    fakestt:\n      type: command\n      command: echo turn on the lights\n',
    )
    const window = await w.launch({
      prefs: shell === 'classic' ? { [SHELL_KEY]: 'false' } : {},
      switches: FAKE_MIC,
    })
    const mic = shell === 'portal' ? '[aria-label="Dictate"]' : '[aria-label="Voice dictation"]'
    const input =
      shell === 'portal' ? 'textarea[aria-label="Message Hermes"]' : '[role="textbox"][contenteditable]'
    await guard(w, window, `voice-${shell}`, async () => {
      await window.waitFor(`!!document.querySelector(${JSON.stringify(mic)})`, 'the mic')
      await window.click(mic)
      await window.waitFor(`!!document.querySelector('[aria-label="Stop dictation"]')`, 'recording')
      await Bun.sleep(1_200)
      await window.click('[aria-label="Stop dictation"]')
      const words = await window.waitFor<string>(
        `(e => (e?.value ?? e?.innerText ?? '').trim() || null)(document.querySelector(${JSON.stringify(input)}))`,
        'the words in the composer',
        30_000,
      )
      expect(words).toBe('turn on the lights')
      await window.eval(`document.querySelector(${JSON.stringify(input)}).focus()`)
      await window.press('Enter')
      await window.waitFor(has('Lights are on.'), 'the reply')
    })
  })
}

/**
 * Taking a conversation back, in the real app against the real backend, both shells: Refresh on a
 * reply runs its prompt again, editing a sent prompt runs the edit in its place, and Restore (after
 * its question) runs a prompt again from there. Each time the rows after the prompt leave the
 * thread, and the model is sent the conversation without them (`sessions.rewind`).
 */

import { afterEach, expect, test } from 'bun:test'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World } from './world'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const count = (text: string): string => `document.body.innerText.split(${JSON.stringify(text)}).length - 1`

/** The user messages of the newest chat request the fake model was sent (titles aside). */
const lastPrompts = (w: World): string[] => {
  const chats = w
    .requests()
    .filter(r => Array.isArray(r.body['messages']) && r.body['stream'] === true)
    .map(r => r.body['messages'])
  const last = chats.at(-1)
  if (!Array.isArray(last)) return []
  const messages: unknown[] = last
  return messages.flatMap(m =>
    typeof m === 'object' && m !== null && 'role' in m && m.role === 'user' && 'content' in m
      ? [typeof m.content === 'string' ? m.content : JSON.stringify(m.content)]
      : [],
  )
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: refresh a reply, edit a prompt, restore a checkpoint`, async () => {
    const w = await World.create(
      [
        { text: 'First answer.' },
        { text: 'Second answer.' },
        { text: 'Edited answer.' },
        { text: 'Restored answer.' },
      ],
      { aux: 'Facts' },
    )
    world = w
    const window = await w.launch({ prefs: shell === 'classic' ? { [SHELL_KEY]: 'false' } : {} })
    await guard(w, window, `rewind-${shell}`, async () => {
      await sendPrompt(window, shell, 'Tell me a fact')
      await window.waitFor(has('First answer.'), 'the first answer')
      await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')

      // Refresh: the same prompt runs again; the old answer leaves.
      await window.waitFor(
        `!!document.querySelector('.response-action[aria-label="Refresh"]:not([disabled])')`,
        'Refresh',
      )
      await window.click('.response-action[aria-label="Refresh"]')
      await window.waitFor(has('Second answer.'), 'the refreshed answer')
      await window.waitFor(`!${has('First answer.')}`, 'the first answer to leave')
      expect(await window.eval<number>(count('Tell me a fact'))).toBe(1)
      expect(lastPrompts(w)).toEqual(['Tell me a fact'])
      await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')

      // Edit: click the bubble, replace the words, Enter.
      await window.click('button.prompt-bubble[aria-label="Edit message"]')
      await window.waitFor(
        `document.activeElement?.classList.contains('prompt-edit-field')`,
        'the edit field',
      )
      await window.eval(`document.activeElement.textContent = ''`)
      await window.type('Tell me another fact')
      await window.press('Enter')
      await window.waitFor(has('Edited answer.'), 'the edited answer')
      await window.waitFor(`!${has('Second answer.')} && !${has('Tell me a fact')}`, 'the old turn to leave')
      expect(lastPrompts(w)).toEqual(['Tell me another fact'])
      await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')

      // Restore: asked first, then the prompt runs again from its place.
      await window.click('button.prompt-meta-button[aria-label="Restore checkpoint"]')
      await window.waitFor(has('Restore to this checkpoint?'), 'the restore question')
      await window.eval(
        `[...document.querySelectorAll('.app-dialog-button')].find(b => b.innerText === 'Restore & rerun').click()`,
      )
      await window.waitFor(has('Restored answer.'), 'the restored answer')
      await window.waitFor(`!${has('Edited answer.')}`, 'the edited answer to leave')
      expect(await window.eval<number>(count('Tell me another fact'))).toBe(1)
      expect(lastPrompts(w)).toEqual(['Tell me another fact'])
      await window.screenshot(`${w.dir}/rewind-${shell}.png`)
    })
  }, 180_000)
}

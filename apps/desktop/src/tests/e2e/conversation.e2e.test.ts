/**
 * A conversation end to end in the real app, both shells: type a prompt and press Enter, watch
 * the reply stream with its reasoning and a tool call, see the turn settle into main's folded
 * "Worked for" line with the answer under it, and find the chat in the list under its title.
 */

import { afterEach, expect, test } from 'bun:test'

import { World, type AppWindow } from './world'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const TOOL_TURN = [
  {
    reasoning: 'I should run the command.',
    tool_calls: [{ name: 'terminal', arguments: { command: 'echo hello-from-tool' } }],
    chunk_delay: 0.05,
  },
  { text: 'The tool printed **hello-from-tool**.', chunk_delay: 0.05 },
]

export const guard = async (w: World, window: AppWindow, name: string, run: () => Promise<void>) => {
  try {
    await run()
  } catch (error) {
    await window.screenshot(`${w.dir}/${name}-fail.png`).catch(() => undefined)
    throw new Error(`${String(error)}\n${window.page.logs.join('\n')}\n${w.output.slice(-3000)}`, {
      cause: error,
    })
  } finally {
    window.close()
    window.process?.kill('SIGKILL')
  }
}

const textbox = (shell: string): string =>
  shell === 'portal' ? 'textarea[aria-label="Message Hermes"]' : '[role="textbox"][contenteditable]'

/** Focus the composer, type `text` and press Enter. */
export const sendPrompt = async (window: AppWindow, shell: string, text: string): Promise<void> => {
  await window.waitFor(`!!document.querySelector(${JSON.stringify(textbox(shell))})`, 'the composer')
  await window.eval(`document.querySelector(${JSON.stringify(textbox(shell))}).focus()`)
  await window.type(text)
  await window.press('Enter')
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: send, stream reasoning and a tool call, settle with the answer`, async () => {
    const w = await World.create(TOOL_TURN, { aux: 'Echo test' })
    world = w
    const window = await w.launch({ prefs: shell === 'classic' ? { [SHELL_KEY]: 'false' } : {} })
    await guard(w, window, `send-${shell}`, async () => {
      await sendPrompt(window, shell, 'Run the echo command please')
      // The prompt is drawn at Enter and the route moves to the new session.
      await window.waitFor(
        `document.body.innerText.includes('Run the echo command please')`,
        'the prompt row',
      )
      await window.waitFor(`/^#\\/\\d{8}_/.test(location.hash)`, 'the session route')
      // The tool row appears while the turn runs (live), then the turn settles.
      await window.waitFor(
        `[...document.querySelectorAll('button')].some(b => /Ran echo hello-from-tool|Running echo hello-from-tool/.test(b.innerText))`,
        'the tool row',
      )
      await window.waitFor(`document.body.innerText.includes('Worked for')`, 'the folded work line')
      const answer = await window.waitFor<string>(
        `document.querySelector('.response-text')?.innerText`,
        'the answer',
      )
      expect(answer).toContain('The tool printed hello-from-tool.')
      expect(await window.eval<string>(`document.querySelector('.md-strong')?.innerText`)).toBe(
        'hello-from-tool',
      )
      // Once idle, the composer offers voice again (no Stop).
      await window.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
      // The title the backend generated names the chat in the list.
      await window.waitFor(`document.body.innerText.includes('Echo test')`, 'the generated title in the list')
      await window.screenshot(`${w.dir}/send-${shell}.png`)
    })
  }, 120_000)
}

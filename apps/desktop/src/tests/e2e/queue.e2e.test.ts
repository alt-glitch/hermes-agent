/**
 * Talking while the agent works, end to end in the real app, Portal: Queue parks a prompt
 * (main's "1 Queued" stack above the composer) and it runs when the turn ends; Steer hands words
 * to the running turn after its tool call; Enter with words redirects the live turn (the default
 * `display.busy_input_mode`, `interrupt`). The server owns the queue; the window only mirrors it.
 */

import { afterEach, expect, test } from 'bun:test'

import { guard, sendPrompt } from './conversation.e2e.test'
import { World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`
const idle = `!document.querySelector('[aria-label="Stop"]') && !document.querySelector('[aria-label="Stop the current run"]')`
const busy = `!!document.querySelector('[aria-label="Stop"]')`

/** The message box, the same editor in Portal. */
const TEXTBOX = '[data-composer-input]'

/** Type into the composer without pressing Enter. */
const typeInto = async (window: AppWindow, text: string): Promise<void> => {
  await window.eval(`document.querySelector(${JSON.stringify(TEXTBOX)}).focus()`)
  await window.type(text)
}

/** Every user message the model was sent, across all its requests. */
const userWords = (w: World): string =>
  w
    .requests()
    .filter(r => r.body['stream'] === true)
    .map(r => JSON.stringify(r.body['messages']))
    .join('\n')

test(`portal: queue a prompt, steer a running turn, redirect with Enter`, async () => {
  const w = await World.create(
    [
      { delay: 2.5, text: 'First answer.' },
      { text: 'Queued answer.' },
      { tool_calls: [{ name: 'terminal', arguments: { command: 'sleep 3' } }], chunk_delay: 0.02 },
      { text: 'Steered answer.' },
      { text: 'Cut short: this reply streams slowly enough to be stopped.', chunk_delay: 0.4 },
      { text: 'Redirected answer.' },
    ],
    { aux: 'Talking' },
  )
  world = w
  const window = await w.launch()
  await guard(w, window, `queue-portal`, async () => {
    // Queue: the prompt waits above the composer, then runs after the turn.
    await sendPrompt(window, 'First prompt')
    await window.waitFor(busy, 'the first turn to run')
    await typeInto(window, 'Queued prompt')
    await window.waitFor(`!!document.querySelector('[aria-label="Queue message"]')`, 'Queue')
    await window.click('[aria-label="Queue message"]')
    await window.waitFor(has('1 Queued'), 'the queue stack')
    await window.waitFor(has('First answer.'), 'the first answer')
    await window.waitFor(has('Queued answer.'), 'the queued prompt to run')
    await window.waitFor(`!${has('1 Queued')}`, 'the stack to empty')
    await window.waitFor(idle, 'the queued turn to end')
    expect(userWords(w)).toContain('Queued prompt')

    // Steer: words reach the running turn after its tool call.
    await sendPrompt(window, 'Third prompt')
    await window.waitFor(
      `[...document.querySelectorAll('button')].some(b => /sleep 3/.test(b.innerText))`,
      'the tool row',
    )
    await typeInto(window, 'Steer words')
    await window.waitFor(`!!document.querySelector('[aria-label="Steer the current run"]')`, 'Steer')
    await window.click('[aria-label="Steer the current run"]')
    await window.waitFor(has('Steered answer.'), 'the steered answer')
    // The steer is drawn as the user's words, without the marker the model reads.
    expect(await window.eval<boolean>(has('OUT-OF-BAND'))).toBe(false)
    expect(await window.eval<boolean>(has('Steer words'))).toBe(true)
    await window.waitFor(idle, 'the steered turn to end')
    const steered = w.requests().findLast(r => r.body['stream'] === true)
    expect(JSON.stringify(steered?.body['messages'])).toContain('Steer words')

    // Redirect: Enter with words mid-turn stops the live turn and runs the new words.
    await sendPrompt(window, 'Fourth prompt')
    await window.waitFor(has('Cut sho'), 'the fourth reply to stream')
    await typeInto(window, 'Redirect words')
    await window.press('Enter')
    await window.waitFor(has('Redirected answer.'), 'the redirected answer')
    expect(await window.eval<boolean>(has('enough to be stopped.'))).toBe(false)
    expect(userWords(w)).toContain('Redirect words')
  })
})

test(`portal: a Stop that reaches the server after its turn ended leaves the next turn running`, async () => {
  const w = await World.create(
    [
      { delay: 6, text: 'First answer.' },
      { delay: 2, text: 'Queued answer.' },
    ],
    { aux: 'Late stop' },
  )
  world = w
  const window = await w.launch()
  await guard(w, window, `late-stop`, async () => {
    await sendPrompt(window, 'First prompt')
    // The turn has started (the prompt is stored): until then the window has no turn to name, and
    // a Stop names none (it stops whatever runs, as before).
    await window.waitFor(
      `[...document.querySelectorAll('.prompt-row')].some(r => r.innerText.includes('First prompt') && r.dataset.pending === 'false')`,
      'the first turn to start',
    )
    await typeInto(window, 'Queued prompt')
    await window.waitFor(`!!document.querySelector('[aria-label="Queue message"]')`, 'Queue')
    await window.click('[aria-label="Queue message"]')
    await window.waitFor(has('1 Queued'), 'the queue stack')
    // The network holds the Stop (main's race: completion wins the RPC, a218e81c0d) until the
    // first turn has ended and the queued one runs; then it arrives.
    await window.eval(`(() => {
      const send = WebSocket.prototype.send
      window.heldStops = []
      window.releaseStops = () => { for (const [socket, raw] of window.heldStops) send.call(socket, raw); return window.heldStops.length }
      WebSocket.prototype.send = function(raw){
        if (JSON.parse(raw).method === 'turn.interrupt') { window.heldStops.push([this, raw]); return }
        return send.call(this, raw)
      }
    })()`)
    // Stop while the first turn is still the one on screen.
    expect(await window.eval<boolean>(has('First answer.'))).toBe(false)
    await window.click('[aria-label="Stop"]')
    await window.waitFor('window.heldStops.length === 1', 'the Stop on the wire')
    // It names the turn it stops.
    expect(await window.eval<string | null>('JSON.parse(window.heldStops[0][1]).params.turn')).toBeString()
    await window.waitFor(has('First answer.'), 'the first answer')
    await window.waitFor(`!${has('1 Queued')} && ${busy}`, 'the queued prompt to run')
    expect(await window.eval<number>('window.releaseStops()')).toBe(1)
    await window.waitFor(has('Queued answer.'), 'the queued answer, not stopped by the late Stop')
  })
})

test(`portal: Stop pauses the queue until Resume`, async () => {
  const w = await World.create(
    [
      { text: 'Cut short: this reply streams slowly enough to be stopped.', chunk_delay: 0.4 },
      { text: 'Queued answer.' },
    ],
    { aux: 'Stop holds' },
  )
  world = w
  const window = await w.launch()
  await guard(w, window, `stop-holds`, async () => {
    await sendPrompt(window, 'First prompt')
    await window.waitFor(has('Cut sho'), 'the reply to stream')
    await typeInto(window, 'Queued prompt')
    await window.waitFor(`!!document.querySelector('[aria-label="Queue message"]')`, 'Queue')
    await window.click('[aria-label="Queue message"]')
    await window.waitFor(has('1 Queued'), 'the queue stack')
    await window.click('[aria-label="Stop"]')
    // The stopped turn ends and nothing starts by itself: the queue waits, paused (main's
    // "Stop pauses the queue"), and the model never saw the queued words.
    await window.waitFor(has('1 Queued — paused'), 'the paused queue')
    await window.waitFor(idle, 'the stopped turn to end')
    expect(userWords(w)).not.toContain('Queued prompt')
    expect(await window.eval<boolean>(has('Queued answer.'))).toBe(false)
    // Resume runs it.
    await window.eval(
      `[...document.querySelectorAll('.composer-status button')].find(b => b.innerText.trim() === 'Resume').click()`,
    )
    await window.waitFor(has('Queued answer.'), 'the queued prompt to run after Resume')
    await window.waitFor(`!${has('1 Queued')}`, 'the stack to empty')
    expect(userWords(w)).toContain('Queued prompt')
  })
})

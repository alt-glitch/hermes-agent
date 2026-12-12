/** Exercise the renderer and live stream while keeping the speaker and notification center idle. */
import { expect, test } from 'bun:test'

import { sendPrompt } from './conversation.e2e.test'
import { World } from './world'

test('portal: a muted completion sound can be previewed and a live reply plays the selected preset once', async () => {
  const world = await World.create([{ text: 'First muted reply' }, { text: 'Second audible reply' }])
  try {
    const window = await world.launch({
      prefs: {
        'hermes.desktop.completionSoundVariantId': '8',
        'hermes.desktop.hapticsMuted': 'true',
      },
    })
    await window.eval(`{
      window.pitches = []
      window.released = 0
      window.AudioContext = class {
        currentTime = 0
        state = 'running'
        createOscillator() {
          return Object.assign(new EventTarget(), {
            frequency: {setValueAtTime(f) {window.pitches.push(f)}},
            connect(){}, start(){},
            stop(){this.dispatchEvent(new Event('ended'))}
          })
        }
        createGain() {
          return {connect(){}, gain: {setValueAtTime(){}, exponentialRampToValueAtTime(){}}}
        }
        async close(){window.released++}
      }
      location.hash = '#/settings?tab=notifications'
    }`)
    const mute = '[role="switch"][aria-label="Mute interface sounds"]'
    const preview = "[...document.querySelectorAll('button')].find(b => b.innerText.trim() === 'Preview')"
    await window.waitFor(
      `document.querySelector('${mute}')?.getAttribute('aria-checked') === 'true'`,
      'saved mute switch',
    )
    expect(await window.eval("document.querySelector('.sp-body [role=combobox]')?.innerText.trim()")).toBe(
      'IBM terminal',
    )
    await window.eval(`${preview}.click()`)
    await window.waitFor('window.released === 1', 'preview closed')
    expect(await window.eval('window.pitches')).toEqual([988, 659])
    await window.eval("location.hash = '#/'")
    await sendPrompt(window, 'Speak quietly')
    await window.waitFor(
      "document.body.innerText.includes('First muted reply') && !document.querySelector('[aria-label=Stop]')",
      'settled mute turn',
    )
    expect(await window.eval('window.released')).toBe(1)
    const route = await window.eval<string>('location.hash')
    await window.eval("location.hash = '#/settings?tab=notifications'")
    await window.waitFor(`!!document.querySelector('${mute}')`, 'notification settings')
    await window.click(mute)
    await window.waitFor(
      `document.querySelector('${mute}').getAttribute('aria-checked') === 'false'`,
      'sound enabled',
    )
    await window.eval(`location.hash = ${JSON.stringify(route)}`)
    await sendPrompt(window, 'Say that again')
    await window.waitFor(
      "document.body.innerText.includes('Second audible reply') && window.released === 2",
      'completed live cue',
    )
    expect(await window.eval('window.pitches')).toEqual([988, 659, 988, 659])
    window.close()
  } finally {
    world.close()
  }
}, 180_000)

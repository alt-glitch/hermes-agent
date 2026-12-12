/** The system chord is handled in Electron. DevTools key events bypass native accelerators. */
import { afterEach, expect, test } from 'bun:test'
import { pressKeys } from '../../../tests/e2e/harness'
import { mapped } from '../../../tests/e2e/rows/windows'
import { guard, sendPrompt } from './conversation.e2e.test'
import { AppWindow, Page, until, World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const summon = () => pressKeys('Control_L', 'Shift_L', 'space')
const waitHidden = (quick: AppWindow, what: string) =>
  until(async () => ((await mapped(quick.page)) ? null : true), 15000, what)
const box = "document.querySelector('.quick-entry-input')"
const shown = 'document.hasFocus() && document.activeElement===' + box
const answer = (text: string) =>
  `[...document.querySelectorAll('.response-text')].some(row=>row.innerText.includes(${JSON.stringify(text)})) && !document.querySelector('[aria-label=Stop]')`

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: Quick Entry targets current, new and recent chats without losing the focused draft`, async () => {
    const w = await World.create(
      [
        { text: 'First answer' },
        { text: 'On the current chat' },
        { text: 'A separate thread' },
        { text: 'On the background chat' },
      ],
      { aux: 'Quick chat' },
    )
    world = w
    const app = await w.launch({
      prefs: shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {},
    })
    await guard(w, app, 'quick-entry-' + shell, async () => {
      await sendPrompt(app, shell, 'Original message')
      await app.waitFor(answer('First answer'), 'original reply')
      const first = await app.eval<string>('location.hash')
      const session = first.slice(2)
      await app.eval(`document.querySelector('[data-composer-input]').focus()`)
      await app.type('Unsent in main')
      await app.eval("location.hash = '#/profiles'")
      await app.waitFor('!!document.querySelector(".overlay-page, .overlay-backdrop")', 'overlay')
      const existing = new Set((await AppWindow.targets(app.port)).map(item => item.webSocketDebuggerUrl))
      summon()
      const out = await until(
        async () =>
          (await AppWindow.targets(app.port)).find(
            item => item.type === 'page' && !existing.has(item.webSocketDebuggerUrl),
          ),
        15000,
        'Quick Entry window',
      )
      const quick = new AppWindow(await Page.open(out.webSocketDebuggerUrl, out.url), app.port)
      try {
        const submit = async (target: string, text: string) => {
          summon()
          await quick.waitFor(shown + ' && ' + box + '.value === ""', 'empty input')
          const select = "document.querySelector('#quick-entry-target')"
          await quick.waitFor(
            `[...${select}.options].some(o=>o.value===${JSON.stringify(target)})`,
            'available target',
          )
          await quick.eval(`{
             const select = ${select}
             select.value=${JSON.stringify(target)}
             select.dispatchEvent(new Event('change',{bubbles:true}))
           }`)
          await quick.type(text)
          await quick.press('Enter')
          await waitHidden(quick, 'entry dismissed')
        }
        await quick.waitFor(shown, 'ready input')
        await quick.type('Sent from a small window')
        await quick.press('Escape')
        await waitHidden(quick, 'escaped')
        summon()
        await quick.waitFor(shown, 'restored')
        expect(await quick.eval(box + '.value')).toBe('Sent from a small window')
        pressKeys('Control_L', 'w')
        await waitHidden(quick, 'closed by native key')
        summon()
        await quick.waitFor(shown, 'restored after native close')
        expect(await quick.eval(box + '.value')).toBe('Sent from a small window')
        await quick.press('Enter')
        await waitHidden(quick, 'delivery confirmed')
        await app.waitFor(answer('On the current chat'), 'current chat reply')
        expect(await app.eval('location.hash')).toBe(first)
        expect(await app.eval(`document.querySelector('[data-composer-input]').textContent`)).toBe(
          'Unsent in main',
        )
        await submit('new', 'Create another chat')
        await app.waitFor(answer('A separate thread'), 'new chat')
        const fresh = await app.eval<string>('location.hash')
        expect(fresh).not.toBe(first)
        await submit(session, 'Send to the earlier chat in the background')
        expect(await app.eval('location.hash')).toBe(fresh)
        await app.eval(`location.hash=${JSON.stringify(first)}`)
        await app.waitFor(answer('On the background chat'), 'named background reply')
        expect(await app.eval(`document.querySelector('[data-composer-input]').textContent`)).toBe(
          'Unsent in main',
        )
      } finally {
        quick.page.close()
      }
    })
  }, 120000)
}

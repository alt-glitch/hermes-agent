/** A loopback image service supplies geometric draft and animation fixtures. */
import { expect, test } from 'bun:test'
import { appendFileSync } from 'node:fs'
import { join } from 'node:path'
import { guard } from './conversation.e2e.test'
import { World } from './world'

test('portal: pet generation charges only after explicit draft and hatch actions, adoption installs the preview', async () => {
  const world = await World.create([])
  const requests: string[] = []
  let draft = '',
    row = ''
  const provider = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    async fetch(request) {
      const path = new URL(request.url).pathname
      requests.push(path)
      await request.arrayBuffer()
      return Response.json({ data: [{ b64_json: path.endsWith('/edits') ? row : draft }] })
    },
  })
  try {
    appendFileSync(
      join(world.home, 'config.yaml'),
      `image_gen:\n  provider: openai\n  openai:\n    base_url: http://127.0.0.1:${provider.port}/v1\n`,
    )
    const window = await world.launch({ env: { HOME: world.dir } })
    await guard(world, window, 'pet-studio', async () => {
      await window.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer')
      const fixture = (grid: boolean) =>
        window.eval<string>(`(()=>{
        const canvas=document.createElement('canvas')
        canvas.width=${grid ? 192 : 64}
        canvas.height=${grid ? 128 : 64}
        const pen=canvas.getContext('2d')
        for(let i=0;i<${grid ? 6 : 1};i++){
          pen.fillStyle='#4787c2'
          pen.fillRect(i%3*64+8,Math.floor(i/3)*64+8,25+3*i,48)
        }
        return canvas.toDataURL().split(',')[1]
      })()`)
      draft = await fixture(false)
      row = await fixture(true)
      const chord = { key: 'k', code: 'KeyK', windowsVirtualKeyCode: 75, modifiers: 2 }
      await window.page.call('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...chord })
      await window.page.call('Input.dispatchKeyEvent', { type: 'keyUp', ...chord })
      await window.waitFor(
        `document.activeElement===document.querySelector('[role=dialog] [role=combobox]')`,
        'command palette',
      )
      await window.type('Generate a pet')
      await window.waitFor(
        `document.querySelector('[role=option][aria-selected=true]')?.innerText.startsWith('Generate a pet')`,
        'pet command selected',
      )
      await window.press('Enter')
      const ready = (stage: string) =>
        window.waitFor(`!!document.querySelector('.s-pet-studio[data-stage="${stage}"]')`, stage + ' stage')
      await ready('empty')
      await window.eval("document.querySelector('.s-pet-studio input.s-input').focus()")
      await window.type('Tess')
      await window.eval("document.querySelector('.s-pet-studio textarea').focus()")
      await window.type('A tiny blue square')
      expect(await window.text('.s-pet-studio')).toContain('charge')
      expect(requests).toHaveLength(0)
      const act = async (name: string) => {
        const button = `[...document.querySelectorAll('.s-pet-studio button:enabled')].find(e=>e.innerText===${JSON.stringify(name)})`
        await window.waitFor(`!!${button}`, name + ' enabled')
        await window.eval(`${button}.click()`)
      }
      await act('Generate 4 looks')
      await ready('choosing')
      expect(requests).toEqual(Array(4).fill('/v1/images/generations'))
      await window.click('.s-pet-looks button:nth-child(3)')
      await window.waitFor(
        `!!document.querySelector('.s-pet-looks button:nth-child(3)[aria-pressed=true]')`,
        'chosen draft',
      )
      expect(requests).toHaveLength(4)
      await act('Hatch')
      await ready('preview')
      expect(requests.slice(4)).toEqual(Array(8).fill('/v1/images/edits'))
      await window.waitFor("!!document.querySelector('.s-pet-preview .pet-sprite')", 'animated preview')
      expect(await window.eval("!!document.querySelector('.pet-companion')")).toBe(false)
      await window.screenshot(join(world.dir, 'pet-preview.png'))
      await act('Adopt')
      await window.waitFor(
        "document.querySelector('.s-pet-choice[aria-pressed=true]')?.innerText.includes('Tess') && !!document.querySelector('.pet-companion .pet-sprite')",
        'active adopted companion',
      )
      expect(requests).toHaveLength(12)
    })
  } finally {
    world.close()
    await provider.stop(true)
  }
}, 120_000)

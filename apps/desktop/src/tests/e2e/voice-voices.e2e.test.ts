/** The ElevenLabs voice ID offers the account's own voices (main's Settings > Voice dynamic list over
 *  /api/audio/elevenlabs/voices), read with the profile's key from a local ElevenLabs stand-in. */
import { afterEach, expect, test } from 'bun:test'
import { appendFileSync, writeFileSync } from 'node:fs'
import { createServer, type Server } from 'node:http'
import { join } from 'node:path'

import { guard } from './conversation.e2e.test'
import { World } from './world'

let world: World | null = null
let server: Server | null = null
afterEach(async () => {
  world?.close()
  world = null
  const running = server
  server = null
  if (running) await new Promise(resolve => running.close(resolve))
})

test('the ElevenLabs voice ID lists the account voices by name, the key never reaching the window', async () => {
  const keys: string[] = []
  server = createServer((request, response) => {
    keys.push(String(request.headers['xi-api-key'] ?? ''))
    response.setHeader('Content-Type', 'application/json')
    response.end(
      JSON.stringify({
        voices: [
          { voice_id: 'v-rachel', name: 'Rachel', category: 'premade' },
          { voice_id: 'v-mine', name: 'My clone', category: 'cloned' },
        ],
      }),
    )
  })
  const running = server
  await new Promise<void>(resolve => running.listen(0, '127.0.0.1', resolve))
  const address = running.address()
  if (address === null || typeof address === 'string') throw new Error('no stand-in port')
  const w = await World.create([])
  world = w
  appendFileSync(
    join(w.home, 'config.yaml'),
    `tts:\n  provider: elevenlabs\n  elevenlabs:\n    base_url: http://127.0.0.1:${address.port}\n`,
  )
  writeFileSync(join(w.home, '.env'), 'ELEVENLABS_API_KEY=el-e2e-secret\n')
  const app = await w.launch()
  await guard(w, app, 'elevenlabs-voices', async () => {
    await app.eval('location.hash = "#/settings?tab=config:voice"')
    await app.waitFor(
      `!![...document.querySelectorAll('button')].find(e => e.innerText.trim() === 'Text to speech')`,
      'the voice settings',
    )
    await app.eval(
      `[...document.querySelectorAll('button')].find(e => e.innerText.trim() === 'Text to speech').click()`,
    )
    const options = `[...document.querySelectorAll('datalist option')].map(o => o.value + '=' + o.label)`
    await app.waitFor(`${options}.includes('v-rachel=Rachel (premade)')`, 'the account voices')
    expect(await app.eval<string[]>(options)).toEqual(expect.arrayContaining(['v-mine=My clone (cloned)']))
    expect(keys.every(key => key === 'el-e2e-secret') && keys.length > 0).toBe(true)
    expect(await app.eval<boolean>("document.documentElement.outerHTML.includes('el-e2e-secret')")).toBe(
      false,
    )
  })
})

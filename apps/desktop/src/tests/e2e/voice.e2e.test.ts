/**
 * Dictation end to end in the real app, both shells: the mic records (Chromium's fake microphone),
 * Stop sends the take to `voice.transcribe` on the real backend, whose speech-to-text is a command
 * provider here, and the words land in the composer; Enter sends them.
 */

import { afterEach, expect, test } from 'bun:test'
import { appendFileSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { until, World } from './world'

const SHELL_KEY = 'hermes.desktop.agentShell.v1'
const FAKE_MIC = ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream']

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const has = (text: string): string => `document.body.innerText.includes(${JSON.stringify(text)})`

/** A real PCM WAV so Chromium decodes and plays it, even with no sound card. */
const audio = (home: string) => {
  const samples = 12_000
  const wav = Buffer.alloc(44 + samples * 2)
  wav.write('RIFF')
  wav.writeUInt32LE(wav.length - 8, 4)
  wav.write('WAVEfmt ', 8)
  wav.writeUInt32LE(16, 16)
  wav.writeUInt16LE(1, 20)
  wav.writeUInt16LE(1, 22)
  wav.writeUInt32LE(8_000, 24)
  wav.writeUInt32LE(16_000, 28)
  wav.writeUInt16LE(2, 32)
  wav.writeUInt16LE(16, 34)
  wav.write('data', 36)
  wav.writeUInt32LE(samples * 2, 40)
  for (let i = 0; i < samples; i++) wav.writeInt16LE(Math.round(40 * Math.sin(i * 0.2)), i * 2 + 44)
  writeFileSync(join(home, 'speech.wav'), wav)
}

const speech = (home: string) => {
  appendFileSync(
    join(home, 'config.yaml'),
    `tts:\n  provider: tone\n  providers:\n    tone:\n      type: command\n      format: wav\n      command: cat {input_path} > "${home}/spoken.txt" && cp "${home}/speech.wav" {output_path}\n`,
  )
}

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
    const input = '[data-composer-input]'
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

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: read aloud, recover from a provider error and stop playback`, async () => {
    const w = await World.create([{ text: 'The **actual** reply.' }], { aux: 'Spoken reply' })
    world = w
    speech(w.home)
    const window = await w.launch({ prefs: shell === 'classic' ? { [SHELL_KEY]: 'false' } : {} })
    await guard(w, window, `speech-${shell}`, async () => {
      await sendPrompt(window, shell, 'Please speak')
      const ready = `!!document.querySelector('[data-playback="idle"]:enabled')`
      await window.waitFor(ready, 'read aloud action')
      await window.click('[data-playback="idle"][aria-label="Read aloud"]')
      await window.waitFor(has('Read aloud failed'), 'synthesis error')
      await window.waitFor(ready, 'retry enabled')
      audio(w.home)
      await window.click('[data-playback="idle"][aria-label="Read aloud"]')
      await window.waitFor(`!!document.querySelector('[data-playback="speaking"]')`, 'audio playing')
      expect(readFileSync(join(w.home, 'spoken.txt'), 'utf8')).toBe('The actual reply.')
      await window.click('[aria-label="Stop reading"]')
      await window.waitFor(ready, 'playback stopped')
    })
  }, 120_000)
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: voice conversation mutes, speaks the actual reply, listens again and accepts a spoken stop`, async () => {
    const w = await World.create([{ text: 'The **blue** door.' }], { aux: 'A conversation' })
    world = w
    speech(w.home)
    audio(w.home)
    const take = join(w.home, 'input.txt')
    writeFileSync(take, 'Which door?')
    appendFileSync(
      join(w.home, 'config.yaml'),
      `voice:\n  barge_in: false\n  silence_duration: 8\nstt:\n  provider: heard\n  providers:\n    heard:\n      command: cat "${take}"\n`,
    )
    const window = await w.launch({
      prefs: shell === 'classic' ? { [SHELL_KEY]: 'false' } : {},
      switches: FAKE_MIC,
    })
    const start =
      shell === 'portal' ? '[aria-label="Talk to Hermes"]' : '[aria-label="Start voice conversation"]'
    const listening = `!!document.querySelector('.voice-strip[data-phase="listening"][data-muted="false"]')`
    const submit = '[aria-label="Stop listening and send"]'
    await guard(w, window, `voice-conversation-${shell}`, async () => {
      await window.waitFor(`!!document.querySelector(${JSON.stringify(start)})`, 'start conversation')
      await window.click(start)
      await window.waitFor(listening, 'first recording')
      await window.click('[aria-label="Mute microphone"]')
      await window.waitFor(`!!document.querySelector('.voice-strip[data-muted="true"]')`, 'muted')
      await window.click('[aria-label="Unmute microphone"]')
      await window.waitFor(listening, 'new recording')
      await Bun.sleep(700)
      await window.click(submit)
      await window.waitFor(has('Which door?'), 'spoken prompt')
      await window.waitFor(
        `!!document.querySelector('.voice-strip[data-phase="speaking"]')`,
        'speaking reply',
      )
      expect(readFileSync(join(w.home, 'spoken.txt'), 'utf8')).toBe('The blue door.')
      await window.waitFor(listening, 'listening again')
      writeFileSync(take, 'Hey Hermes, stop!')
      await Bun.sleep(700)
      await window.click(submit)
      await window.waitFor(
        `!document.querySelector('.voice-strip') && !!document.querySelector(${JSON.stringify(start)})`,
        'spoken stop',
      )
      expect(await window.eval(has('Hey Hermes, stop!'))).toBe(false)
      expect(await window.eval(has('The blue door.'))).toBe(true)
    })
  }, 120_000)
}

test('a voice provider and automatic reading selected in settings speak the next reply after restart', async () => {
  const w = await World.create([{ text: 'Welcome **back**.' }], { aux: 'Voice preferences' })
  world = w
  audio(w.home)
  const config = join(w.home, 'config.yaml')
  appendFileSync(
    config,
    `tts:\n  provider: edge\n  providers:\n    local-voice:\n      type: command\n      format: wav\n      command: cat {input_path} > "${w.home}/spoken.txt" && cp "${w.home}/speech.wav" {output_path}\n`,
  )
  const first = await w.launch()
  await guard(w, first, 'voice-provider', async () => {
    await first.waitFor(`!!document.querySelector('[data-composer-input]')`, 'the composer')
    await first.eval('location.hash = "#/settings?tab=config:voice"')
    const read = '[role="switch"][aria-label="Read replies aloud in this app"]'
    const select = '[role="combobox"][aria-label="Text-To-Speech Provider"]'
    await first.waitFor(`!!document.querySelector('${read}')`, 'desktop voice preference')
    await first.click(read)
    await first.waitFor(
      `document.querySelector('${read}')?.getAttribute('aria-checked') === 'true'`,
      'read aloud enabled',
    )
    await first.eval(
      `[...document.querySelectorAll('button')].find(e=>e.innerText.trim()==='Text to speech').click()`,
    )
    await first.waitFor(`document.querySelector('${select}')?.innerText.trim() === 'edge'`, 'speech provider')
    await first.eval(`document.querySelector('${select}').focus()`)
    await first.press('Enter')
    const voice = `[...document.querySelectorAll('[role="option"]')].find(e=>e.innerText.trim()==='local-voice')`
    await first.waitFor(`!!(${voice})`, 'command provider')
    await first.eval(`(${voice}).focus()`)
    await first.press('Enter')
    await until(
      async () => /provider:\s*local-voice/.test(readFileSync(config, 'utf8')) || null,
      15_000,
      'voice provider saved to profile',
    )
    await first.waitFor(`!document.querySelector('[aria-label="Edge Voice"]')`, 'old provider fields removed')
  })
  const second = await w.launch()
  await guard(w, second, 'automatic-reading', async () => {
    await sendPrompt(second, 'portal', 'Welcome me back')
    await second.waitFor(`!!document.querySelector('[data-playback="speaking"]')`, 'automatic playback')
    expect(readFileSync(join(w.home, 'spoken.txt'), 'utf8')).toBe('Welcome back.')
    await second.waitFor(
      `!!document.querySelector('[data-playback="idle"]:enabled')`,
      'automatic playback finished',
    )
  })
}, 180_000)

/** A second Chromium WebRTC peer stands in for the remote voice service. Only
 * localhost is used. The answer and all control events take the production path. */
test('GPT-Live exchanges WebRTC audio and delegates once to the active Hermes chat', async () => {
  const w = await World.create([{ text: 'It is in the kitchen.' }], { aux: 'Live conversation' })
  world = w
  const offer = Promise.withResolvers<string>()
  const answer = Promise.withResolvers<string>()
  const server = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    async fetch(request) {
      if (
        new URL(request.url).pathname !== '/v1/live/sessions' ||
        request.headers.get('Authorization') !== 'Bearer local-test-key'
      )
        return new Response('wrong endpoint', { status: 403 })
      const body = (await request.json()) as { transport: { sdp: string } }
      offer.resolve(body.transport.sdp)
      return Response.json({ transport: { type: 'webrtc', sdp: await answer.promise } })
    },
  })
  try {
    appendFileSync(
      join(w.home, 'config.yaml'),
      `voice:\n  voice_chat_mode: gpt-live\n  gpt_live:\n    api_key: local-test-key\n    base_url: http://127.0.0.1:${server.port}/v1\n`,
    )
    const window = await w.launch({ switches: FAKE_MIC })
    await guard(w, window, 'voice-live', async () => {
      await window.waitFor(
        `!!document.querySelector('[aria-label="Talk to Hermes"]')`,
        'live conversation button',
      )
      await window.click('[aria-label="Talk to Hermes"]')
      const sdp = await Promise.race([offer.promise, Bun.sleep(15_000).then(() => null)])
      if (!sdp) throw new Error('missing local SDP offer')
      expect(sdp).toContain('m=audio')
      const result = await window.eval<string>(`(async()=>{
        const peer=window.testPeer=new RTCPeerConnection()
        window.heard=[]
        peer.ondatachannel=({channel})=>{
          window.testChannel=channel
          channel.onmessage=e=>window.heard.push(JSON.parse(e.data))
        }
        peer.ontrack=({track})=>{window.testTrack=track}
        await peer.setRemoteDescription({type:'offer',sdp:${JSON.stringify(sdp)}})
        await peer.setLocalDescription(await peer.createAnswer())
        if(peer.iceGatheringState !== 'complete') await new Promise(resolve=>{
          peer.onicegatheringstatechange=()=>{if(peer.iceGatheringState==='complete')resolve()}
          setTimeout(resolve,3000)
        })
        return peer.localDescription.sdp
      })()`)
      answer.resolve(result)
      await window.waitFor(
        `window.testChannel?.readyState==='open' && window.testTrack?.readyState==='live'`,
        'WebRTC audio and data',
      )
      await window.click('[aria-label="Mute microphone"]')
      await window.waitFor(`window.heard.some(e=>e.type==='session.input_audio.mute')`, 'mute event')
      await window.click('[aria-label="Unmute microphone"]')
      await window.waitFor(`window.heard.some(e=>e.type==='session.input_audio.unmute')`, 'unmute event')
      await window.eval(`[
        {type:'session.input_transcript.delta', delta:'Where is '},
        {type:'session.input_transcript.delta', delta:'the bowl?'},
        {type:'session.delegation.created', delegation:{id:'ask'}},
        {type:'session.delegation.created', delegation:{id:'ask'}}
      ].forEach(e=>window.testChannel.send(JSON.stringify(e)))`)
      await window.waitFor(has('Where is the bowl?'), 'delegated spoken request')
      await window.waitFor(has('It is in the kitchen.'), 'visible answer')
      const replies = await window.waitFor<{ delegation_id: string; content: string }>(
        `window.heard.find(e=>e.type==='session.commentary.append')`,
        'spoken answer',
      )
      expect(replies.delegation_id).toBe('ask')
      expect(replies.content).toBe('It is in the kitchen.')
      await window.eval(
        `window.testChannel.send(JSON.stringify({type:'session.input_transcript.delta',delta:'stop'}))`,
      )
      await window.waitFor(
        `!document.querySelector('.voice-strip') && window.testChannel.readyState==='closed'`,
        'spoken stop and channel shutdown',
      )
      expect(await window.eval(`window.heard.filter(e=>e.type==='session.commentary.append').length`)).toBe(1)
      await window.eval('window.testPeer.close()')
    })
  } finally {
    answer.resolve('')
    await server.stop(true)
  }
}, 120_000)

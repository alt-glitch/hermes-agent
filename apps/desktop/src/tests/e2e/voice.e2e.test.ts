/**
 * Dictation end to end in the real app, Portal: the mic records (Chromium's fake microphone),
 * Stop sends the take to `voice.transcribe` on the real backend, whose speech-to-text is a command
 * provider here, and the words land in the composer; Enter sends them.
 */

import { afterEach, expect, test } from 'bun:test'
import { appendFileSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { dropFile } from './flows.e2e.test'
import { type AppWindow, until, World } from './world'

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

test(`portal: dictate into the composer and send`, async () => {
  const w = await World.create([{ text: 'Lights are on.' }], { aux: 'Dictated' })
  world = w
  appendFileSync(
    join(w.home, 'config.yaml'),
    'stt:\n  provider: fakestt\n  providers:\n    fakestt:\n      type: command\n      command: echo turn on the lights\n',
  )
  const window = await w.launch({
    switches: FAKE_MIC,
  })
  const mic = '[aria-label="Dictate"]'
  const input = '[data-composer-input]'
  await guard(w, window, `voice-portal`, async () => {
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

test(`portal: read aloud, recover from a provider error and stop playback`, async () => {
  const w = await World.create([{ text: 'The **actual** reply.' }], { aux: 'Spoken reply' })
  world = w
  speech(w.home)
  const window = await w.launch()
  await guard(w, window, `speech-portal`, async () => {
    await sendPrompt(window, 'Please speak')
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

test(`portal: voice conversation mutes, speaks the actual reply, listens again and accepts a spoken stop`, async () => {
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
    switches: FAKE_MIC,
  })
  const start = '[aria-label="Talk to Hermes"]'
  const listening = `!!document.querySelector('.voice-strip[data-phase="listening"][data-muted="false"]')`
  const submit = '[aria-label="Stop listening and send"]'
  await guard(w, window, `voice-conversation-portal`, async () => {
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
    await window.waitFor(`!!document.querySelector('.voice-strip[data-phase="speaking"]')`, 'speaking reply')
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
    await sendPrompt(second, 'Welcome me back')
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

/** The model boundary returns consecutive hits only after a local cue file.
 * Chromium still captures and frames the actual microphone and the backend
 * loads the detector via its normal optional package lookup. */
test('wake word arms the microphone, starts a fresh conversation and rearms when it ends', async () => {
  const w = await World.create([], { aux: 'Wake conversation' })
  world = w
  const cue = join(w.dir, 'cue')
  writeFileSync(
    join(w.dir, 'pyopen_wakeword.py'),
    `
from pathlib import Path
cue = Path(${JSON.stringify(cue)})
class OpenWakeWordFeatures:
    @classmethod
    def from_builtin(cls):
        return cls()
    def process_streaming(self, data):
        assert len(data) == 2560
        yield data
    def close(self):
        pass

class OpenWakeWord:
    @classmethod
    def from_model(cls, model):
        assert Path(model).read_bytes()[4:8] == b"TFL3"
        return cls()
    def process_streaming(self, data):
        yield float(cue.exists())
    def close(self):
        cue.unlink(missing_ok=True)
`,
  )
  const config = join(w.home, 'config.yaml')
  appendFileSync(config, 'wake_word:\n  capture: client\n  provider: openwakeword\n  phrase: hey hermes\n')
  const win = await w.launch({
    switches: FAKE_MIC,
    env: { PYTHONPATH: w.dir, HERMES_DISABLE_LAZY_INSTALLS: '1' },
  })
  await guard(w, win, 'wake-word', async () => {
    const menu = '[aria-label="Voice options"]'
    const choice = `[...document.querySelectorAll('[role="menuitemcheckbox"]')].find(e => e.innerText.includes('Wake word'))`
    const listening = `!!document.querySelector('[data-wake-listening="true"]')`
    const toggle = async () => {
      await win.eval(`document.querySelector('${menu}').focus()`)
      await win.press('Enter')
      await win.waitFor(`!!(${choice})`, 'wake word switch')
      await win.eval(`(${choice}).focus()`)
      await win.press('Enter')
      await win.press('Escape')
    }
    await win.waitFor(`!!document.querySelector('${menu}')`, 'voice menu')
    expect(await win.eval(listening)).toBe(false)
    await toggle()
    await win.waitFor(listening, 'wake word listening')
    writeFileSync(cue, 'now')
    await win.waitFor(
      `!!document.querySelector('.voice-strip[data-phase="listening"]')`,
      'voice conversation',
    )
    expect(await win.eval(listening)).toBe(false)
    await win.click('[aria-label="End voice conversation"]')
    await win.waitFor(listening, 'wake word rearmed')
    await toggle()
    await win.waitFor(`!(${listening})`, 'microphone released')
    expect(readFileSync(config, 'utf8')).toMatch(/wake_word:[\s\S]*enabled: false/)
  })
}, 120_000)

test('live dictation previews provisional text, commits once and falls back on a dropped stream', async () => {
  const w = await World.create([], { aux: 'Streaming dictation' })
  world = w
  let upgrades = 0
  let partialSent = false
  let received = 0
  let uploads = 0
  let starts = 0
  const server = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    async fetch(request, host) {
      const url = new URL(request.url)
      if (request.headers.get('authorization') !== 'Bearer local-dictation')
        return new Response('', { status: 401 })
      if (
        url.pathname === '/v1/realtime' &&
        url.searchParams.get('intent') === 'transcription' &&
        host.upgrade(request)
      ) {
        upgrades++
        return
      }
      if (url.pathname === '/v1/audio/transcriptions') {
        const form = await request.formData()
        if (!form.get('file')) return new Response('', { status: 400 })
        uploads++
        return new Response('rescued recording')
      }
      return new Response('', { status: 404 })
    },
    websocket: {
      message(socket, data) {
        const event = JSON.parse(String(data)) as { type: string; audio?: string }
        if (event.type === 'session.update') {
          starts++
          return
        }
        if (event.type === 'input_audio_buffer.append') {
          received += Buffer.from(event.audio ?? '', 'base64').length
          if (starts > 1) {
            socket.close()
            return
          }
          if (!partialSent) {
            socket.send(
              JSON.stringify({ type: 'conversation.item.input_audio_transcription.delta', delta: 'blue' }),
            )
            partialSent = true
          }
        }
        if (event.type === 'input_audio_buffer.commit')
          socket.send(
            JSON.stringify({
              type: 'conversation.item.input_audio_transcription.completed',
              transcript: 'blue sky',
            }),
          )
      },
    },
  })
  try {
    appendFileSync(
      join(w.home, 'config.yaml'),
      `stt:\n  streaming: true\n  provider: openai\n  cloud_trim_silence: false\n  openai:\n    base_url: http://127.0.0.1:${server.port}/v1\n    api_key: local-dictation\n`,
    )
    const win = await w.launch({ switches: FAKE_MIC })
    await guard(w, win, 'streaming-dictation', async () => {
      const mic = '[aria-label="Dictate"]'
      const stop = '[aria-label="Stop dictation"]'
      const draft = `(e => (e?.value ?? e?.innerText ?? '').trim())(document.querySelector('[data-composer-input]'))`
      await win.waitFor(`!!document.querySelector('${mic}')`, 'microphone')
      await win.click(mic)
      await win
        .waitFor(
          `document.querySelector('.dictation-partial')?.textContent === 'blue'`,
          'live partial',
          12_000,
        )
        .catch((error: unknown) => {
          throw new Error(
            `Live STT upgrades=${upgrades} starts=${starts} bytes=${received} partial=${partialSent}`,
            { cause: error },
          )
        })
      expect(await win.eval(draft)).toBe('')
      await win.click(stop)
      await win.waitFor(`${draft} === 'blue sky'`, 'committed words')
      expect(received).toBeGreaterThanOrEqual(4800)
      expect(uploads).toBe(0)
      await win.click(mic)
      await until(() => (starts === 2 ? true : null), 20_000, 'retry stream')
      await Bun.sleep(900)
      await win.click(stop)
      await win.waitFor(`${draft}.includes('rescued recording')`, 'file fallback')
      expect(uploads).toBe(1)
    })
  } finally {
    await server.stop(true)
  }
}, 120_000)

test('leaving the composer during stop and send drops the late transcript and allows a fresh take', async () => {
  const w = await World.create([{ text: 'Fresh reply.' }], { aux: 'Late transcript' })
  world = w
  const release = Promise.withResolvers<void>()
  let uploads = 0
  const server = Bun.serve({
    hostname: '127.0.0.1',
    port: 0,
    async fetch(request) {
      if (new URL(request.url).pathname !== '/v1/audio/transcriptions')
        return new Response('', { status: 404 })
      const body = await request.formData()
      if (!body.get('file')) return new Response('', { status: 400 })
      uploads++
      if (uploads === 1) {
        await release.promise
        return new Response('stale words')
      }
      return new Response('fresh words')
    },
  })
  try {
    appendFileSync(
      join(w.home, 'config.yaml'),
      `stt:\n  streaming: false\n  provider: openai\n  cloud_trim_silence: false\n  openai:\n    base_url: http://127.0.0.1:${server.port}/v1\n    api_key: local-dictation\n`,
    )
    const win = await w.launch({ switches: FAKE_MIC })
    await guard(w, win, 'leave-dictation', async () => {
      const dictate = async () => {
        await win.waitFor(`!!document.querySelector('[aria-label="Dictate"]')`, 'the microphone')
        await win.click('[aria-label="Dictate"]')
        await win.waitFor(`!!document.querySelector('.dictation-send:enabled')`, 'recording')
        await Bun.sleep(900)
        await win.click('.dictation-send')
      }
      const compose = await win.eval<string>('location.hash')
      await dictate()
      await until(() => (uploads === 1 ? true : null), 20_000, 'pending transcription')
      await win.eval('location.hash = "#/settings?tab=config:voice"')
      await win.waitFor(
        `!!document.querySelector('[aria-label="Read replies aloud in this app"]')`,
        'settings',
      )
      release.resolve()
      await win.eval(`location.hash = ${JSON.stringify(compose)}`)
      await dictate()
      await win.waitFor(has('Fresh reply.'), 'the next turn')
      expect(uploads).toBe(2)
      const turns = JSON.stringify(w.requests())
      expect(turns).toContain('fresh words')
      expect(turns).not.toContain('stale words')
    })
  } finally {
    release.resolve()
    await server.stop(true)
  }
}, 120_000)

test('portal: sent audio plays from staging and delivered video remembers position and speed across tabs', async () => {
  const w = await World.create(
    dir => [
      {
        text: ['Clip ready.', 'MEDIA:' + join(dir, 'clip.webm'), 'MEDIA:' + join(dir, 'repaired.wav')].join(
          '\n',
        ),
      },
    ],
    {
      aux: 'Clip ready',
    },
  )
  world = w
  const app = await w.launch()
  await guard(w, app, 'media-playback', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'active chat')
    const clip = await app.eval<string>(`(async()=>{
      const canvas=document.createElement('canvas')
      canvas.width=canvas.height=32
      const ctx=canvas.getContext('2d')
      const stream=canvas.captureStream(12)
      const recorder=new MediaRecorder(stream,{mimeType:'video/webm;codecs=vp8'})
      const data=new Promise(resolve=>recorder.ondataavailable=e=>resolve(e.data))
      recorder.start()
      for(let i=0;i<12;i++){
        ctx.fillStyle=i%2?'#111':'#222'
        ctx.fillRect(0,0,32,32)
        await new Promise(resolve=>setTimeout(resolve,80))
      }
      recorder.stop()
      stream.getTracks().forEach(track=>track.stop())
      return new Uint8Array(await (await data).arrayBuffer()).toBase64()
    })()`)
    writeFileSync(join(w.dir, 'clip.webm'), Buffer.from(clip, 'base64'))
    audio(w.dir)
    const path = join(w.dir, 'speech.wav')
    await dropFile(app, path)
    const original = readFileSync(path)
    writeFileSync(path, 'not audio')
    writeFileSync(join(w.dir, 'repaired.wav'), 'not audio')
    await sendPrompt(app, 'Send the clip')
    const audioElement = "document.querySelector('.prompt-attachments audio')"
    const video = "document.querySelector('.inline-delivery video')"
    await app.waitFor(`!!${video}`, 'video delivery')
    await app.waitFor(`${audioElement}?.duration===1.5`, 'the sent WAV uses the original bytes', 5000)
    await app.waitFor(
      "!!document.querySelector('.inline-delivery .clip-retry')",
      'invalid WAV can be retried',
    )
    writeFileSync(join(w.dir, 'repaired.wav'), original)
    await app.click('.inline-delivery .clip-retry')
    await app.waitFor(
      "document.querySelector('.inline-delivery audio')?.duration===1.5",
      'retry reads the repaired file',
    )
    expect(await app.eval(video + '.preload')).toBe('none')
    await app.eval(`{window.clip=${video};window.clip.muted=true;window.clip.load()}`)
    await app.waitFor('window.clip.readyState>=2', 'decoded video')
    await app.eval('window.clip.playbackRate=1.75;window.clip.currentTime=0.3')
    await app.waitFor(
      "!window.clip.seeking && window.clip.currentTime>0.2 && localStorage.getItem('hermes.desktop.videoPlaybackSpeed')==='1.75'",
      'native position and speed',
    )
    await app.chord('T') // main: no + in the portal strip; Mod+T opens a chat tab
    await app.waitFor('!window.clip.isConnected', 'video row released')
    await app.click('[role="tablist"] [role="tab"]:not([aria-selected="true"])')
    await app.waitFor(
      `${video}?.playbackRate===1.75 && ${video}.currentTime>0.2 && ${video}.paused`,
      'paused position restored',
    )
    await app.eval(`${video}.playbackRate=1`)
    await app.waitFor(
      "localStorage.getItem('hermes.desktop.videoPlaybackSpeed')===null",
      'default clears the preference',
    )
  })
}, 120000)

const recordAndSend = async (app: AppWindow) => {
  await app.click('[aria-label="Dictate"]')
  await app.waitFor("!!document.querySelector('.dictation-send:enabled')", 'ready to record')
  await Bun.sleep(750)
  await app.click('.dictation-send')
}

for (const [take, draft] of [
  ['next question', ''],
  ['', ''],
  ['', 'typed before dictation'],
] as const) {
  const prompt = take || draft
  test(`portal: Stop and send while busy with ${prompt || 'a silent take'}`, async () => {
    const w = await World.create([{ delay: 7, text: 'First answer.' }, { text: 'Follow-up answer.' }], {
      aux: 'Busy dictation',
    })
    world = w
    // The backend filters this common silence hallucination to an empty transcript.
    writeFileSync(join(w.home, 'take.txt'), take || 'thanks for watching')
    appendFileSync(
      join(w.home, 'config.yaml'),
      `display:\n  busy_input_mode: queue\nstt:\n  provider: fakestt\n  providers:\n    fakestt:\n      type: command\n      command: cat "${w.home}/take.txt"\n`,
    )
    const app = await w.launch({ switches: FAKE_MIC })
    await guard(w, app, 'busy-dictation', async () => {
      await sendPrompt(app, 'Start working')
      await app.waitFor(`!!document.querySelector('[aria-label="Stop"]')`, 'a running turn')
      await app.eval(`(() => {
        const send=WebSocket.prototype.send
        window.calls=[]
        WebSocket.prototype.send=function(raw){
          const frame=JSON.parse(raw)
          if(frame.method==='voice.transcribe'){
            this.addEventListener('message',event=>{
              const reply=JSON.parse(event.data)
              if(reply.id===frame.id) window.heard=reply.result?.text
            })
          }
          if(frame.method==='voice.transcribe' || frame.method?.startsWith('turn.'))
            window.calls.push([frame.method,frame.params.mode??null,frame.params.text??null])
          return send.call(this,raw)
        }
      })()`)
      if (draft) {
        await app.eval("document.querySelector('[data-composer-input]').focus()")
        await app.type(draft)
      }
      await recordAndSend(app)
      // A typed draft stays in view while recording (main's Portal), so the field alone does not
      // say the transcript is back: wait for its reply.
      await app.waitFor(
        "!!document.querySelector('[data-composer-input]') && window.calls.length>0 && window.heard!==undefined",
        'transcription settled',
      )
      expect(await app.eval('window.heard')).toBe(take)
      if (prompt) await app.waitFor('window.calls.length>1', 'a decision on the new words')
      expect(await app.eval('window.calls')).toEqual([
        ['voice.transcribe', null, null],
        ...(prompt ? [['turn.send', 'queue', prompt]] : []),
      ])
      if (prompt) await app.waitFor(has('1 Queued'), 'the words queued behind the first turn')
      await app.waitFor(has('First answer.'), 'the first answer preserved')
      if (prompt) await app.waitFor(has('Follow-up answer.'), 'the queued words answered')
      expect(w.requests().filter(r => r.body['stream'] === true)).toHaveLength(prompt ? 2 : 1)
    })
  }, 120_000)
}

test('portal: a peer edit during transcription cannot be overwritten or sent', async () => {
  const w = await World.create([{ text: 'Unexpected send.' }], { aux: 'Concurrent draft' })
  world = w
  appendFileSync(
    join(w.home, 'config.yaml'),
    'stt:\n  provider: fakestt\n  providers:\n    fakestt:\n      type: command\n      command: echo dictated words\n',
  )
  const app = await w.launch({ switches: FAKE_MIC })
  await guard(w, app, 'late-dictation', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer')
    await app.click('[data-composer-input]')
    await app.type('my start')
    await app.eval(`(() => {
      const send=WebSocket.prototype.send
      window.turns=[]
      WebSocket.prototype.send=function(raw){
        const frame=JSON.parse(raw)
        if(frame.method==='voice.transcribe'){
          window.releaseTranscript=()=>send.call(this,raw)
          return
        }
        if(frame.method?.startsWith('turn.')) window.turns.push(frame.method)
        return send.call(this,raw)
      }
    })()`)
    await recordAndSend(app)
    await app.waitFor('!!window.releaseTranscript', 'the transcription request')
    // A peer saved a replacement but the storage event has not yet arrived.
    await app.eval(`(() => {
      const key=Object.keys(localStorage).find(key=>key.startsWith('hermes.desktop.draft.v1:')&&localStorage.getItem(key).includes('my start'))
      if(!key) throw new Error('No saved initial draft')
      window.draftKey=key
      localStorage.setItem(key,localStorage.getItem(key).replace('my start','peer text'))
      window.releaseTranscript()
    })()`)
    // The typed words stay in view while recording (main's Portal): wait for the transcript itself.
    await app.waitFor(
      "document.querySelector('[data-composer-input]')?.innerText.includes('dictated')",
      'transcription completed',
    )
    expect(await app.eval("document.querySelector('[data-composer-input]').innerText.trim()")).toBe(
      'my start dictated words',
    )
    expect(await app.eval('localStorage.getItem(window.draftKey)')).toContain('peer text')
    expect(await app.eval("!!document.querySelector('.composer-unsaved')")).toBe(true)
    expect(await app.eval('window.turns')).toEqual([])
    expect(w.requests()).toHaveLength(0)
  })
}, 120_000)

test('portal: immediate dictation sends only the file references reviewed before recording', async () => {
  const w = await World.create([{ text: 'Source reviewed.' }], { aux: 'Dictated reference' })
  world = w
  const chosen = join(w.home, 'chosen.md')
  const spoken = join(w.home, 'spoken.md')
  writeFileSync(chosen, 'chosen file body')
  writeFileSync(spoken, 'unselected file body')
  appendFileSync(
    join(w.home, 'config.yaml'),
    `stt:\n  provider: fakestt\n  providers:\n    fakestt:\n      type: command\n      command: echo compare @file:${spoken}\n`,
  )
  const app = await w.launch({ switches: FAKE_MIC })
  await guard(w, app, 'dictated-reference', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer')
    await app.click('[data-composer-input]')
    await app.type('Review @file:' + chosen + ' and')
    await app.eval(`(() => {
      const send=WebSocket.prototype.send
      WebSocket.prototype.send=function(raw){
        const frame=JSON.parse(raw)
        if(frame.method==='turn.send') window.sent=frame.params
        return send.call(this,raw)
      }
    })()`)
    await recordAndSend(app)
    await app.waitFor('!!window.sent', 'the dictated turn')
    expect(await app.eval('window.sent.text')).toBe('Review @file:' + chosen + ' and compare @file:' + spoken)
    expect(await app.eval('window.sent.context_paths')).toEqual(['@file:' + chosen])
    await app.waitFor(has('Source reviewed.'), 'the response')
    expect(JSON.stringify(w.requests())).not.toContain('unselected file body')
  })
}, 120_000)

test('portal: a dictated slash command stays editable until the user sends it', async () => {
  const w = await World.create([])
  world = w
  appendFileSync(
    join(w.home, 'config.yaml'),
    'stt:\n  provider: fakestt\n  providers:\n    fakestt:\n      type: command\n      command: echo /help\n',
  )
  const app = await w.launch({ switches: FAKE_MIC })
  await guard(w, app, 'dictated-command', async () => {
    await app.waitFor(`!!document.querySelector('[aria-label="Dictate"]')`, 'the microphone')
    await recordAndSend(app)
    const draft = "document.querySelector('[data-composer-input]')?.innerText.trim()"
    await app.waitFor(
      `${draft}==='/help'||!!document.querySelector('.thread-command')`,
      'completed recognition',
    )
    expect(await app.eval(draft)).toBe('/help')
    expect(await app.eval("!!document.querySelector('.thread-command')")).toBe(false)
    await app.click('.portal-composer-send')
    const output = await app.waitFor<string>(
      "document.querySelector('.thread-command')?.innerText",
      'explicitly submitted command',
    )
    expect(output).toContain('/help')
    expect(output.length).toBeGreaterThan(40)
    expect(w.requests()).toHaveLength(0)
  })
}, 120_000)

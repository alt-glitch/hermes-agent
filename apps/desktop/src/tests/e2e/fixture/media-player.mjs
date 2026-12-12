// Keep the real consent, webview attachment, partition and wrapper. Replace
// only third-party bytes and fail closed if the partition ever changes.
import { app, session } from 'electron'
import { Buffer } from 'node:buffer'
import { appendFileSync } from 'node:fs'
import { join } from 'node:path'

const home = process.env['HERMES_HOME']
const social = process.env['TEST_PLAYER'] === 'social'
const partition = social ? 'hermes-media-instagram-default' : 'hermes-media-youtube-default'
const record = (name, details) => appendFileSync(join(home, name), JSON.stringify(details) + '\n')
app.commandLine.appendSwitch('host-resolver-rules', 'MAP * ~NOTFOUND, EXCLUDE 127.0.0.1')
let installed = false
const intercept = () => {
  const isolated = session.fromPartition(partition, { cache: false })
  let first = true
  isolated.protocol.handle('https', request => {
    record('embed.log', {
      url: request.url,
      referrer: request.headers.get('referer') || request.referrer,
      persistent: isolated.isPersistent(),
    })
    if (social && first) {
      first = false
      return Response.error()
    }
    const measured = social
      ? '<script>parent.postMessage(JSON.stringify({type:"MEASURE",details:{height:231.5}}),"*")</script>'
      : '<script>requestAnimationFrame(()=>requestAnimationFrame(()=>console.log("Offline player painted")))</script>'
    return new Response(
      '<!doctype html><style>body{background:#fa7}</style><h1>Offline player</h1>' + measured,
      {
        headers: { 'Content-Type': 'text/html' },
      },
    )
  })
  installed = true
}
if (app.isReady()) intercept()
else app.once('ready', intercept)
app.on('web-contents-created', (_created, contents) => {
  contents.on('will-attach-webview', (event, prefs, params) => {
    if (
      !installed ||
      params.partition !== partition ||
      !params.src.startsWith('http://127.0.0.1/hermes-media?')
    )
      event.preventDefault()
    // Main mutates this object on attach. Inspect the final preferences.
    contents.once('did-attach-webview', (_attached, guest) => {
      guest.on('console-message', ({ message }) => {
        if (message !== 'Offline player painted') return
        // A guest can finish painting while its host still shows the empty
        // placeholder. Wait for the orange fixture in the composite itself.
        const composited = async () => {
          if (guest.isDestroyed() || contents.isDestroyed()) return
          const frame = await contents.capturePage()
          if (frame.toBitmap().includes(Buffer.from('77aaffff'.repeat(8), 'hex')))
            record('painted.log', message)
          else setTimeout(() => void composited(), 50)
        }
        void composited()
      })
      record('guest.log', {
        preload: !!prefs.preload,
        node: !!prefs.nodeIntegration,
        isolated: !!prefs.contextIsolation,
        sandbox: !!prefs.sandbox,
        partition: guest.session === session.fromPartition(partition),
      })
    })
  })
})
await import('../../../../dist/main.js')

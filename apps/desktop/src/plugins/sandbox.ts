/** A plugin never shares a JS realm with the app. Its sole channel can report
 * registrations, save a private JSON blob, or report a fault. The frame has no
 * network, popups, same-origin access, navigation grant or Electron bridge. */
import type { Candidate } from './discovery'
import { notice, type Instruction, type Load, type Notice } from './messages'

const policy = [
  "default-src 'none'",
  "base-uri 'none'",
  "form-action 'none'",
  "frame-src 'none'",
  "script-src 'unsafe-inline' blob:",
  "style-src 'unsafe-inline'",
  'img-src data: blob:',
  "worker-src 'none'",
].join('; ')

function frameDocument(bundle: string): string {
  return `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${policy}">
<style>
  :root { color-scheme: light dark; font: 14px system-ui,sans-serif }
  body { margin: 0; padding: 16px; overflow-wrap: anywhere; }
  body.status { padding:0;font-size:11px; white-space:nowrap;overflow:hidden;line-height:20px; }
  section { display:flex; align-items:center; justify-content:space-between; gap:16px; padding-block:12px; }
  button,input,select { font: inherit; padding:5px; }
  [aria-pressed=true] { outline: 2px solid Highlight }
</style><body><script>${bundle.replace(/<\/script/gi, '<\\/script')}</script></body>`
}

export interface Sandbox {
  show(node: HTMLElement | null, id: string): void
  send(message: Instruction): void
  close(): void
}

export function launch(
  code: string,
  source: Candidate,
  values: string | null,
  receive: (message: Notice) => void,
): Sandbox {
  const frame = document.createElement('iframe')
  frame.title = source.id
  frame.sandbox.add('allow-scripts')
  frame.referrerPolicy = 'no-referrer'
  frame.setAttribute(
    'allow',
    "camera 'none'; microphone 'none'; geolocation 'none'; clipboard-write 'none'; clipboard-read 'none'",
  )
  frame.style.cssText = 'border:0;display:block;width:100%;height:100%'
  const { port1, port2 } = new MessageChannel()
  let alive = true
  let expiry: number | undefined
  const remove = () => {
    window.clearTimeout(expiry)
    port1.close()
    frame.remove()
  }
  const timer = window.setTimeout(
    () => receive({ kind: 'failure', message: 'Plugin did not register within ten seconds.' }),
    10000,
  )
  port1.addEventListener('message', ({ data }: MessageEvent<unknown>) => {
    if (!alive) {
      if (data === 'disposed') remove()
      return
    }
    const parsed = notice.parse(data)
    if (!parsed.ok) {
      receive({ kind: 'failure', message: 'Invalid plugin response. Check the desktop SDK contract.' })
      return
    }
    if (parsed.value.kind !== 'save') window.clearTimeout(timer)
    receive(parsed.value)
  })
  port1.start()
  const send = (message: Instruction) => port1.postMessage(message)
  const start: Load = { id: source.id, source: source.source, values }
  frame.addEventListener(
    'load',
    () => {
      if (alive) frame.contentWindow?.postMessage(start, '*', [port2])
    },
    { once: true },
  )
  frame.srcdoc = frameDocument(code)
  frame.hidden = true
  frame.style.display = 'none'
  document.body.appendChild(frame)
  return {
    send,
    show(node, id) {
      const destination = node ?? document.body
      // Reparenting a live frame with appendChild would start the plugin over.
      if (frame.parentElement !== destination) destination.moveBefore(frame, null)
      frame.hidden = !node
      frame.style.display = node ? 'block' : 'none'
      send({ kind: 'show', id })
    },
    close() {
      if (!alive) return
      alive = false
      window.clearTimeout(timer)
      frame.style.display = 'none'
      send({ kind: 'dispose' })
      // Let synchronous cleanup finish. A failed or unresponsive module
      // cannot keep its document alive by withholding the acknowledgement.
      expiry = window.setTimeout(remove, 250)
    },
  }
}

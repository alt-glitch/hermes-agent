import { previewDocument } from '@hermes/desktop-ipc'

/** The only messages accepted from a widget. A send is a proposal. Nothing
 * goes to the agent until the user accepts the exact text outside the frame. */
export interface Proposal {
  readonly id: number
  readonly prompt: string
}

export type Receipt =
  | { readonly ok: true }
  | { readonly ok: false; readonly error: 'invalid' | 'undelivered' | 'cancelled' }
  | { readonly ok: false; readonly error: 'too_long'; readonly maxLength: number }
  | { readonly ok: false; readonly error: 'throttled'; readonly retryAfterMs: number }

export type WidgetEvent =
  | { kind: 'size'; height: number }
  | { kind: 'proposal'; request: Proposal }
  | { kind: 'reject'; id: number; reason: Receipt }

export const widgetEvent = (
  data: unknown,
  token: string,
  elapsed: number,
  pending: boolean,
): WidgetEvent | null => {
  if (!data || typeof data !== 'object' || !('widget' in data) || data.widget !== token) return null
  if ('height' in data && typeof data.height === 'number' && Number.isFinite(data.height) && data.height > 0)
    return { kind: 'size', height: Math.min(1200, Math.max(120, Math.ceil(data.height))) }
  if (!('id' in data) || typeof data.id !== 'number' || !Number.isSafeInteger(data.id)) return null
  const { id } = data
  if (!('prompt' in data) || typeof data.prompt !== 'string' || !data.prompt.trim())
    return { kind: 'reject', id, reason: { ok: false, error: 'invalid' } }
  if (data.prompt.length > 500)
    return { kind: 'reject', id, reason: { ok: false, error: 'too_long', maxLength: 500 } }
  if (pending || elapsed < 1000)
    return {
      kind: 'reject',
      id,
      reason: { ok: false, error: 'throttled', retryAfterMs: pending ? 1000 : Math.ceil(1000 - elapsed) },
    }
  return { kind: 'proposal', request: { id, prompt: data.prompt } }
}

export const widgetTheme = () => {
  const root = document.documentElement
  const style = getComputedStyle(root)
  return {
    '--foreground': style.getPropertyValue('--foreground'),
    '--muted-foreground': style.getPropertyValue('--ui-text-secondary'),
    '--accent': style.getPropertyValue('--ui-accent'),
    '--border': style.getPropertyValue('--ui-stroke-tertiary'),
    '--card': style.getPropertyValue('--ui-surface-background'),
    'color-scheme': root.classList.contains('dark') ? 'dark' : 'light',
    'font-family': getComputedStyle(document.body).fontFamily,
  }
}

/** Installed before any widget code. The opaque frame gets no app API, only
 * send(prompt) and the foreground/accent/font values of the current theme. */
export const widgetDocument = (html: string, token: string) => {
  const theme = JSON.stringify(widgetTheme()).replaceAll('<', '\\u003c')
  return previewDocument(
    `
    <style>html,body{margin:0;padding:0;background:transparent;color:var(--foreground)}</style>
    <script>
    (() => {
      const widget = ${JSON.stringify(token)}
      document.currentScript.remove()
      function apply(values) {
        for (const [name, value] of Object.entries(values))
          document.documentElement.style.setProperty(name, value)
      }
      apply(${theme})
      const outstanding = new Map()
      let next = 0
      const send = prompt => new Promise(resolve => {
        const id = ++next
        if (typeof prompt !== "string") return resolve({ok:false,error:"invalid"})
        const timer = setTimeout(() => {
          outstanding.delete(id)
          resolve({ok:false,error:"timeout"})
        }, 120000)
        outstanding.set(id, result => { clearTimeout(timer); resolve(result) })
        parent.postMessage({widget, id, prompt}, "*")
      })
      window.hermes = Object.freeze({send})
      addEventListener("click", event => {
        const button = event.target.closest?.("[data-hermes-send]")
        if (button) { event.preventDefault(); void send(button.dataset.hermesSend) }
      })
      addEventListener("message", event => {
        if (event.source !== parent || !event.data) return
        if (event.data.theme) apply(event.data.theme)
        const {id, receipt} = event.data
        if (receipt && outstanding.has(id)) {
          outstanding.get(id)(receipt)
          outstanding.delete(id)
        }
      })
      addEventListener("DOMContentLoaded", () => {
        new ResizeObserver(() => {
          const height = Math.max(document.body.scrollHeight, document.body.getBoundingClientRect().height)
          parent.postMessage({widget, height}, "*")
        }).observe(document.body)
      })
    })()
    </script>` + html,
  )
}

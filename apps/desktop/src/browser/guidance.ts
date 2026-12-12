import type { WebviewTag } from 'electron'
import { GUEST_CONTROLS, guestControls, type GuestControl } from '@hermes/desktop-ipc'

export const visibleGuest = (view: WebviewTag) =>
  view.isConnected &&
  !view.closest('[hidden],[inert],[data-pane-hidden]') &&
  view.checkVisibility({ visibilityProperty: true, opacityProperty: true }) &&
  view.clientWidth > 0 &&
  view.clientHeight > 0

/** Bind a response to a single request on one live main-frame document.
 * Navigation replaces this handle even when the URL is unchanged. */
export const guestDocument = (view: WebviewTag) => {
  let frame: string | undefined
  const inspect = () =>
    new Promise<readonly GuestControl[]>((resolve, reject) => {
      const id = crypto.randomUUID()
      const fail = () => {
        close()
        reject(new Error('The preview page did not answer. Retry on the current page.'))
      }
      const timer = setTimeout(fail, 2000)
      const close = () => {
        clearTimeout(timer)
        view.removeEventListener('ipc-message', receive)
      }
      const receive = (event: Electron.IpcMessageEvent) => {
        if (event.channel !== GUEST_CONTROLS || event.args[0] !== id) return
        const controls = guestControls.parse(event.args[1])
        const current = event.frameId.join(':')
        if (!controls.ok || (frame && frame !== current) || !visibleGuest(view)) return fail()
        frame = current
        close()
        resolve(controls.value)
      }
      view.addEventListener('ipc-message', receive)
      void view.send(GUEST_CONTROLS, id).catch(fail)
    })
  return { view, inspect }
}
export type GuestDocument = ReturnType<typeof guestDocument>

export const guestRect = (view: WebviewTag, control: GuestControl | null) => {
  const box = view.getBoundingClientRect()
  if (!control) return new DOMRect(box.x + box.width / 2, box.y + box.height / 2, 0, 0)
  return new DOMRect(
    box.x + control.x * box.width,
    box.y + control.y * box.height,
    Math.min(control.width, 1 - control.x) * box.width,
    Math.min(control.height, 1 - control.y) * box.height,
  )
}

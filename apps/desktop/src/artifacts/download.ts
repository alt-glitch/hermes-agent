import type { Services } from '../app/services'
import { available, localPath, type LibraryItem } from './library'
import { deliveryRequest, served } from './remote'

/** The dialog and temporary file belong to main. Return bytes for this one
 * delivery only while its gateway and original profile are still attached. */
export async function saveDelivery({ bridge, backends, t }: Services, item: LibraryItem) {
  const target = backends.terminal
  const unavailable = t.t('fileMenu.revealUnavailable')
  if (!target || target.gateway !== item.chat.owner.connection || !available(item, backends))
    throw new Error(unavailable)
  const path = localPath(item)
  const inline = item.value.startsWith('data:image/') ? item.value.slice(item.value.indexOf(',') + 1) : null
  if (!path && !inline && !served(item)) throw new Error(unavailable)
  const id = crypto.randomUUID()
  const profile = item.reader ?? item.chat.owner.profile
  const attached = backends.attached(profile)
  let active = true
  const fail = (error: string) => {
    if (!active) return
    active = false
    bridge.send('file.part', { id, error: error.slice(0, 2048) || unavailable })
  }
  const stop = attached.subscribe(() => {
    if (!attached.get()) fail(unavailable)
  })
  let bytes: Uint8Array | undefined
  let version: string | undefined
  let next = 0
  const send = async (offset: number) => {
    if (offset !== next || path) throw new Error(unavailable)
    if (inline) {
      bytes ??= Uint8Array.fromBase64(inline)
      const data = bytes.subarray(offset, offset + (1 << 20))
      next += data.byteLength
      bridge.send('file.part', { id, offset, size: bytes.byteLength, data: data.toBase64() })
      return
    }
    const client = await backends.client(profile)
    if (!active) return
    const chunk = await client.call('sessions.download_artifact', {
      delivery: deliveryRequest(item),
      offset,
      ...(version && { version }),
    })
    if (!active) return
    version ??= chunk.version
    if (!version || version !== chunk.version || !attached.get()) throw new Error(unavailable)
    next += 1 << 20
    bridge.send('file.part', { id, offset, size: chunk.size, data: chunk.data })
  }
  const listen = bridge.on('file.next', event => {
    if (active && event.id === id)
      void send(event.offset).catch((error: unknown) =>
        fail(error instanceof Error ? error.message : unavailable),
      )
  })
  try {
    return await bridge.invoke('file.save', {
      id,
      path,
      name: item.label,
      gateway: target.gateway,
      generation: target.generation,
    })
  } finally {
    active = false
    stop()
    listen()
  }
}

import type { ArtifactChunk, WireClient } from '@hermes/wire'
import type { Services } from '../app/services'
import { available, localPath, type LibraryItem } from './library'
import { deliveryRequest, served } from './remote'

export const saveWithFeedback = async (
  { toasts, t }: Services,
  name: string,
  save: () => Promise<boolean>,
) => {
  try {
    if (await save()) toasts.show({ kind: 'success', title: t.t('fileMenu.downloadSaved'), message: name })
  } catch (error) {
    toasts.show({
      kind: 'error',
      title: t.t('fileMenu.downloadFailed'),
      message: error instanceof Error ? error.message : String(error),
    })
  }
}

type Source =
  | { readonly path: string }
  | { readonly inline: string }
  | {
      readonly read: (client: WireClient, offset: number, version?: string) => Promise<ArtifactChunk>
      readonly version?: string
    }

export async function saveDelivery(services: Services, item: LibraryItem) {
  const { backends, t } = services
  const target = backends.terminal
  const unavailable = t.t('fileMenu.revealUnavailable')
  if (!target || target.gateway !== item.chat.owner.connection || !available(item, backends))
    throw new Error(unavailable)
  const path = localPath(item)
  const inline = item.value.startsWith('data:image/') ? item.value.slice(item.value.indexOf(',') + 1) : null
  const profile = item.reader ?? item.chat.owner.profile
  const lifetime = item.lifetime?.signal
  if (path) return saveFile(services, profile, item.label, { path }, lifetime)
  if (inline) return saveFile(services, profile, item.label, { inline }, lifetime)
  if (!served(item)) throw new Error(unavailable)
  return saveFile(
    services,
    profile,
    item.label,
    {
      read: (client, offset, version) =>
        client.call('sessions.download_artifact', {
          delivery: deliveryRequest(item),
          offset,
          ...(version && { version }),
        }),
    },
    lifetime,
  )
}

/** The dialog and temporary file belong to main. Return bytes for one file
 * only while its gateway and original profile are still attached. */
export async function saveFile(
  { bridge, backends, t }: Services,
  profile: string,
  name: string,
  source: Source,
  lifetime?: AbortSignal,
) {
  const target = backends.terminal
  const unavailable = t.t('fileMenu.revealUnavailable')
  const attached = backends.attached(profile)
  if (lifetime?.aborted || !target || ('read' in source && !attached.get())) throw new Error(unavailable)
  const id = crypto.randomUUID()
  let active = true
  const fail = (error: string) => {
    if (!active) return
    active = false
    bridge.send('file.part', { id, error: error.slice(0, 2048) || unavailable })
  }
  const retire = () => fail(unavailable)
  lifetime?.addEventListener('abort', retire, { once: true })
  const stop = attached.subscribe(() => {
    if (!attached.get()) fail(unavailable)
  })
  let bytes: Uint8Array | undefined
  let version = 'read' in source ? source.version : undefined
  let next = 0
  const send = async (offset: number) => {
    if (offset !== next || 'path' in source) throw new Error(unavailable)
    if ('inline' in source) {
      bytes ??= Uint8Array.fromBase64(source.inline)
      const data = bytes.subarray(offset, offset + (1 << 20))
      next += data.byteLength
      bridge.send('file.part', { id, offset, size: bytes.byteLength, data: data.toBase64() })
      return
    }
    const client = await backends.client(profile)
    if (!active) return
    const chunk = await source.read(client, offset, version)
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
      path: 'path' in source ? source.path : null,
      name,
      gateway: target.gateway,
      generation: target.generation,
    })
  } finally {
    active = false
    lifetime?.removeEventListener('abort', retire)
    stop()
    listen()
  }
}

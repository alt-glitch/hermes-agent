/** Remote paths always belong to the backend that issued the chat. The
 * desktop sends a message reference back, never a local filesystem request. */
import type { ArtifactFile, ReadArtifact } from '@hermes/wire'
import type { Backends } from '../app/backends'
import { localHost, type LibraryItem } from './library'

type Delivery = Pick<
  LibraryItem,
  'value' | 'chat' | 'identity' | 'message' | 'source' | 'reader' | 'lifetime'
>

export const served = (item: Delivery) => !localHost(item) && !/^(?:https?:|data:)/i.test(item.value)

export const readRemote = async (
  backends: Backends,
  item: Delivery,
  thumbnail = false,
): Promise<ArtifactFile> => {
  if (!served(item)) throw new Error('This chat belongs to another machine.')
  return readDelivery(backends, item, thumbnail)
}

/** Active widgets on both local and remote machines must pass the owning
 * server's transcript check and its restricted file read. */
export const readDelivery = async (
  backends: Backends,
  item: Delivery,
  thumbnail = false,
): Promise<ArtifactFile> => {
  if (item.chat.owner.connection !== backends.connection)
    throw new Error('This chat belongs to another machine.')
  const signal = item.lifetime?.signal
  signal?.throwIfAborted()
  const client = await backends.client(item.reader ?? item.chat.owner.profile)
  signal?.throwIfAborted()
  const file = await client.call('sessions.read_artifact', {
    ...deliveryRequest(item),
    ...(thumbnail ? { thumbnail: true } : {}),
  })
  signal?.throwIfAborted()
  return file
}

export const deliveryRequest = (item: Delivery): ReadArtifact => {
  const { owner, sessionId } = item.chat
  const reader = item.reader ?? owner.profile
  return {
    ...(reader !== owner.profile && { profile: owner.profile }),
    session: sessionId,
    message: item.message,
    identity: item.identity,
    ...(item.source ? { source: item.source } : {}),
  }
}

export const remoteUrl = (file: ArtifactFile): string => {
  const mime = /^[a-z]+\/[a-z0-9+.-]+$/i.test(file.mime) ? file.mime : 'application/octet-stream'
  return 'data:' + mime + ';base64,' + file.data
}

export const remotePreview = (file: ArtifactFile) => {
  if (file.mime === 'application/pdf') return { kind: 'pdf', src: remoteUrl(file) } as const
  for (const kind of ['image', 'audio', 'video'] as const)
    if (file.mime.startsWith(kind + '/')) return { kind, src: remoteUrl(file) }
  const bytes = Uint8Array.fromBase64(file.data)
  if (bytes.subarray(0, 4096).includes(0)) return { kind: 'binary' } as const
  const limit = 512 * 1024
  return {
    kind: 'text',
    markdown: file.mime === 'text/markdown',
    truncated: bytes.length > limit,
    text: new TextDecoder().decode(bytes.subarray(0, limit)),
  } as const
}

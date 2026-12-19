import type { MessageId } from '@hermes/wire'
import { useContext, useMemo, useState } from 'react'
import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { ThreadSession } from '../conversation/thread-session'
import { owner } from '../core/ids'
import { sessionTitle } from '../sessions/title'
import type { AttachmentView } from '../transcript/types'
import { Codicon } from '../ui/icon'
import { isPastedContent } from '../composer/large-paste'
import { ItemPreview, Picture } from './item-preview'
import { Player } from './player'
import type { LibraryItem } from './library'
import './sent-attachments.css'

/** A sent attachment stays with its chat. Never interpret a stored filename
 * as a path on the viewer's computer, even for a local chat. */
export const SentAttachments = ({
  attachments,
  message,
}: {
  readonly attachments: readonly AttachmentView[]
  readonly message: MessageId | null
}) => {
  const { backends, t } = useServices()
  const live = useContext(ThreadSession)
  const profile = useChatProfile()
  const [chosen, select] = useState<string | null>(null)
  const chat = useMemo(
    () => (live ? { owner: owner(backends.connection, profile), sessionId: live.id } : null),
    [live, backends, profile],
  )
  const items = useMemo((): LibraryItem[] => {
    if (!message || !live || !chat) return []
    const header = live.transcript.get().header
    return attachments.map(file => ({
      chat,
      message,
      key: file.id,
      label: file.name,
      value: file.id,
      identity: 'upload:' + file.id,
      kind: file.mime.startsWith('image/') ? 'image' : 'file',
      source: null,
      cwd: null,
      at: 0,
      title: header ? sessionTitle(header) : file.name,
    }))
  }, [live, attachments, message, chat])
  const selected = items.find(item => item.key === chosen)
  return (
    <div className="prompt-attachments">
      {attachments.map((file, index) => {
        const item = items[index]
        const image = file.mime.startsWith('image/')
        const button = (
          <button
            type="button"
            className="prompt-attachment"
            data-photo={image}
            key={file.id}
            title={file.name}
            disabled={!item}
            onClick={() => select(file.id)}
          >
            {image && item ? <Picture item={item} /> : <Codicon name={image ? 'file-media' : 'file'} />}
            <span>{isPastedContent(file.name) ? t.t('desktop.pastedContent') : file.name}</span>
          </button>
        )
        if (item && (file.mime.startsWith('audio/') || file.mime.startsWith('video/')))
          return (
            <div key={file.id} className="prompt-clip">
              {button}
              <Player item={item} />
            </div>
          )
        return button
      })}
      {selected && (
        <ItemPreview item={selected} images={items.filter(item => item.kind === 'image')} select={select} />
      )}
    </div>
  )
}

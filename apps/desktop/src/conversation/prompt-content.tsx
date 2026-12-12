import type { MessageId } from '@hermes/wire'
import { useContext, useMemo, useState } from 'react'
import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import { ItemPreview, Picture } from '../artifacts/item-preview'
import type { LibraryItem } from '../artifacts/library'
import { owner } from '../core/ids'
import { sessionTitle } from '../sessions/title'
import { Codicon } from '../ui/icon'
import { Highlighted, Link } from './markdown'
import { promptParts, sessionTarget, type PromptPart } from './references'
import { SessionLink } from './session-link'
import { ThreadSession } from './thread-session'

type Reference = Extract<PromptPart, { kind: 'reference' }>
const glyphs = new Map([
  ['file', 'file'],
  ['folder', 'folder'],
  ['image', 'file-media'],
  ['url', 'globe'],
  ['skill', 'zap'],
  ['tool', 'tools'],
  ['line', 'list-selection'],
  ['terminal', 'terminal'],
  ['git', 'source-control'],
  ['diff', 'diff'],
  ['staged', 'diff-added'],
  ['session', 'comment-discussion'],
])

const PromptFile = ({ part, message }: { readonly part: Reference; readonly message: MessageId }) => {
  const live = useContext(ThreadSession)
  const { backends } = useServices()
  const profile = useChatProfile()
  const [open, setOpen] = useState(false)
  const { type, value, label } = part
  const photo = type === 'image' || /\.(?:png|jpe?g|webp|gif|bmp|avif)$/i.test(value)
  const item = useMemo((): LibraryItem | null => {
    if (!live) return null
    const header = live.transcript.get().header
    return {
      chat: { owner: owner(backends.connection, profile), sessionId: live.id },
      message,
      key: value,
      label,
      value,
      identity: 'prompt:' + value,
      kind: photo ? 'image' : 'file',
      source: null,
      cwd: null,
      at: 0,
      title: header ? sessionTitle(header) : label,
    }
  }, [live, backends, profile, message, value, label, photo])
  return (
    <>
      <button
        type="button"
        className="chat-reference"
        data-ref={type}
        title={value}
        disabled={!item}
        onClick={() => setOpen(true)}
      >
        {photo && item ? <Picture item={item} /> : <Codicon name="file" size="1em" />}
        <span>{label}</span>
      </button>
      {item && open && <ItemPreview item={item} images={photo ? [item] : []} select={() => setOpen(false)} />}
    </>
  )
}

const Chip = ({ part, message }: { readonly part: Reference; readonly message: MessageId | null }) => {
  const { type, value, label } = part
  if (type === 'session') {
    const target = sessionTarget(value)
    if (target) return <SessionLink target={target} />
  }
  if ((type === 'file' || type === 'image') && message && !/^(?:[a-z][a-z+.-]+:|\\\\|\/\/)/i.test(value))
    return <PromptFile part={part} message={message} />
  const chip = (
    <span className="chat-reference" data-ref={type} title={value}>
      <Codicon name={glyphs.get(type) ?? 'symbol-reference'} size="1em" />
      <span>{label}</span>
    </span>
  )
  if (type === 'url') {
    const url = URL.parse(value)
    if (url && !url.username && !url.password && (url.protocol === 'https:' || url.protocol === 'http:'))
      return <Link href={url.href}>{chip}</Link>
  }
  return chip
}

/** Reference actions are siblings of Edit. Clicking one must not also open
 * an editor, and the editor receives the original prompt, never chip labels. */
export const PromptContent = ({
  text,
  message,
  edit,
}: {
  readonly text: string
  readonly message: MessageId | null
  readonly edit: () => void
}) => {
  const { t, markdown } = useServices()
  const parts = useMemo(() => promptParts(text), [text])
  const label = t.t('assistant.thread.editMessage')
  if (parts.length === 1 && parts[0]?.kind === 'text')
    return (
      <button aria-label={label} className="prompt-bubble" onClick={edit} type="button">
        <span className="prompt-text">{text}</span>
      </button>
    )
  return (
    <div className="prompt-bubble prompt-rich">
      <div className="prompt-text">
        {parts.map((part, index) => {
          if (part.kind === 'reference') return <Chip key={index} part={part} message={message} />
          if (part.kind === 'code' && part.language !== null)
            return (
              <Highlighted
                key={index}
                language={part.language}
                code={part.code}
                highlighter={markdown.highlighter}
              />
            )
          return (
            <button type="button" key={index} className="prompt-prose" tabIndex={-1} onClick={edit}>
              {part.kind === 'code' ? <code dir="ltr">{part.code}</code> : part.text}
            </button>
          )
        })}
      </div>
      <button
        className="prompt-pencil"
        aria-label={label}
        title={label}
        disabled={!message}
        type="button"
        onClick={edit}
      >
        <Codicon name="edit" size="1em" />
      </button>
    </div>
  )
}

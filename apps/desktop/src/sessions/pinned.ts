/** A chat can enter Pinned only from a stored row or tab in this window.
 * The transferable token never identifies or grants access to a chat. */
import type { DragEvent } from 'react'
import type { Services } from '../app/services'
import { createStore } from '../core/store'
import { pinChat, type ChatRef } from '../menus/session-actions'
import type { ChatTab } from '../panes/tabs'

const TYPE = 'application/x-hermes-pin-chat'

// Main's Portal shelf supplies these instructions alongside the localized Pinned heading.
const hints: Readonly<Record<string, string>> = {
  en: 'Drop a chat here to pin it.',
  de: 'Chat hierher ziehen zum Anpinnen.',
  es: 'Arrastra un chat aquí para fijarlo.',
  fr: 'Glissez une conversation ici pour l’épingler.',
  ja: 'ここにチャットをドロップして固定。',
  zh: '将聊天拖到此处即可置顶。',
  'zh-hant': '將聊天拖到此處即可釘選。',
  ru: 'Перетащите чат сюда, чтобы закрепить.',
  ar: 'أسقط محادثة هنا لتثبيتها.',
}
export const pinHint = (locale: string) => hints[locale] ?? hints['en']

export function createPinDrag(services: Services) {
  const active = createStore(false)
  let intent: { token: string; source: Element; chat: ChatRef; tab: ChatTab | undefined } | null = null

  const end = () => {
    if (!intent) return
    intent = null
    active.set(false)
    window.removeEventListener('blur', end)
    window.removeEventListener('dragend', end, true)
    window.removeEventListener('drop', end)
  }
  const start = (event: DragEvent, chat: ChatRef, tab?: ChatTab) => {
    end()
    const token = crypto.randomUUID()
    event.dataTransfer.setData(TYPE, token)
    event.dataTransfer.effectAllowed = 'move'
    intent = { token, source: event.currentTarget, chat, tab }
    active.set(true)
    window.addEventListener('blur', end)
    window.addEventListener('dragend', end, true)
    window.addEventListener('drop', end)
  }
  const target = {
    onDragOver(event: DragEvent) {
      if (!intent || !event.dataTransfer.types.includes(TYPE)) return
      event.preventDefault()
      event.dataTransfer.dropEffect = 'move'
    },
    onDrop(event: DragEvent) {
      if (!intent || intent.token !== event.dataTransfer.getData(TYPE)) return
      event.preventDefault()
      event.stopPropagation()
      const { chat, source, tab } = intent
      end()
      if (!source.isConnected || (tab && services.workspace.tabs.find(chat.profile, chat.session) !== tab))
        return
      void pinChat(services, chat, true)
    },
  }
  return { active, start, end, target }
}

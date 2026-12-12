import { IconWaveSine } from '@tabler/icons-react'
import { Loader2, Square } from 'lucide-react'

import { useChatProfile } from '../app/chat-profile'
import { useServices } from '../app/services'
import type { ResponseBlock } from '../conversation/project'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'

/** Shift-click includes intermediate assistant prose. Tool payloads and reasoning stay silent. */
export const ReadAloud = ({ block }: { readonly block: ResponseBlock }) => {
  const { playback, toasts, t, voice } = useServices()
  const profile = useChatProfile()
  const current = useStore(playback.state)
  const talking = useStore(voice.state, state => state !== null)
  const message = block.through ?? block.key
  const active = current?.message === message && current.profile === profile
  const preparing = active && current.status === 'preparing'
  const label = active ? t.t('assistant.thread.stopReading') : t.t('assistant.thread.readAloud')
  const title = preparing
    ? t.t('assistant.thread.preparingAudio')
    : !active && block.fold?.work.some(item => item.kind === 'text')
      ? `${label} (${t.t('assistant.thread.readAloudFullResponseHint')})`
      : label
  const read = (full: boolean): void => {
    if (active) return current.source === 'conversation' ? voice.stop() : playback.stop()
    const text = full
      ? block.items.flatMap(item => (item.kind === 'text' ? [item.text] : [])).join('\n\n')
      : block.copy
    void playback.play({ source: 'manual', message, profile, text }).catch((error: unknown) =>
      toasts.show({
        kind: 'error',
        title: t.t('assistant.thread.readAloudFailed'),
        message: error instanceof Error ? error.message : String(error),
      }),
    )
  }
  return (
    <button
      aria-label={label}
      aria-pressed={active}
      className="response-action"
      data-playback={active ? current.status : 'idle'}
      disabled={block.live || !block.copy || ((talking || current !== null) && !active)}
      onClick={event => read(event.shiftKey)}
      title={title}
      type="button"
    >
      {preparing ? (
        <Loader2 aria-hidden className="dictation-spin" size={14} />
      ) : active ? (
        <Square aria-hidden fill="currentColor" size={11} />
      ) : t.shell === 'classic' ? (
        <IconWaveSine className="response-action-glyph" size={14} />
      ) : (
        <Codicon name="unmute" />
      )}
    </button>
  )
}

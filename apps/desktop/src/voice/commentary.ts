/** One spoken turn. The output gets progress and completed sentences while Hermes
 * is writing, then only the final unsent tail. The server's speech cleaner removes hidden
 * reasoning, links and code before anything is sent to the voice provider. */
import type { TurnId } from '@hermes/wire'
import type { Transcript } from '../transcript/types'
import type { Reply } from './reply'

interface Channel {
  speak(reply: Reply): Promise<void> | void
  progress?(text: string): void
}

export const spokenTurn = (
  channel: Channel,
  clean: (text: string) => Promise<string>,
  signal: AbortSignal,
) => {
  let rendered: Reply | null = null
  let pending: Promise<void> | null = null
  let lastRead = 0
  let lastPrefix: Reply | null = null
  let failed: { error: unknown } | null = null
  let lastTool: string | null = null

  const publish = async (reply: Reply) => {
    const text = await clean(reply.text)
    if (signal.aborted || !text) return
    const previous = rendered?.message === reply.message ? rendered.text : ''
    const rest = (text.startsWith(previous) ? text.slice(previous.length) : text).trim()
    if (rest) await channel.speak({ message: reply.message, text: rest })
    rendered = { message: reply.message, text }
  }

  const observe = (transcript: Transcript, turn: TurnId) => {
    const active = transcript.turn
    if (signal.aborted || active?.id !== turn || active.stopping) return
    const tool = active.tools.findLast(call => call.status === 'running')
    if (tool && tool.call !== lastTool) {
      lastTool = tool.call
      channel.progress?.(`The agent is running ${tool.name}. No result yet.`)
    }
    // Keep at most one rendering call in flight. A fast model simply reaches
    // finish() before this path needs to run again.
    const now = Date.now()
    if (failed || pending || now - lastRead < 200) return
    const row = transcript.tip ? transcript.extras.get(transcript.tip)?.row : undefined
    if (row?.kind !== 'streaming' || row.turn !== turn) return
    const text = row.text.text
    if (text.includes('```')) return
    const end = Math.max(
      text.lastIndexOf('. '),
      text.lastIndexOf('? '),
      text.lastIndexOf('! '),
      text.lastIndexOf('。'),
    )
    if (end < 0) return
    const prefix = text.slice(0, end + 1)
    if (lastPrefix?.message === row.key && lastPrefix.text === prefix) return
    lastRead = now
    lastPrefix = { message: row.key, text: prefix }
    pending = publish(lastPrefix)
      .catch((error: unknown) => {
        failed = { error }
      })
      .finally(() => {
        pending = null
      })
  }
  const finish = async (reply: Reply | null) => {
    await pending
    if (signal.aborted) return
    if (failed) throw failed.error
    if (reply) await publish(reply)
    if (!signal.aborted && !rendered) channel.progress?.('The agent finished without a spoken result.')
  }
  return { observe, finish }
}

/** The server's credential card owns its input. No draft, undo, history, completion or clipboard reads. */
import type { Prompt, SecretPrompt, SessionId, WireClient } from '@hermes/wire'
import { graphemes } from '../text/width'

interface EditKey {
  readonly name: string
  readonly text: string
  readonly ctrl: boolean
  readonly alt: boolean
}

export class SecretEntry {
  private prompt: SecretPrompt | null = null
  private units: string[] = []
  private cursor = 0
  private waiting = false

  /** Replacement (including a new snapshot with the same id) discards unfinished private input. */
  focus(current: Prompt | null | undefined): void {
    const next = current?.kind === 'secret' ? current : null
    if (this.prompt === next) return
    this.prompt = next
    this.clear()
    this.waiting = false
  }

  clear(): void {
    this.units = []
    this.cursor = 0
  }

  get active(): boolean {
    return this.prompt !== null
  }

  get mask(): string {
    return (
      '*'.repeat(Math.min(16, this.cursor)) + '▍' + '*'.repeat(Math.min(16, this.units.length - this.cursor))
    )
  }

  insert(text: string): void {
    if (!this.active || this.waiting) return
    const before = this.units.slice(0, this.cursor).join('') + text.replace(/\p{Cc}/gu, '')
    this.units = graphemes(before + this.units.slice(this.cursor).join(''))
    this.cursor = graphemes(before).length
  }

  key(key: EditKey, session: SessionId | null, client: WireClient): void {
    const prompt = this.prompt
    if (!prompt || !session || this.waiting || key.alt) return
    const cancel = key.name === 'escape' || (key.ctrl && (key.name === 'c' || key.text === 'c'))
    if (cancel || key.name === 'enter' || key.name === 'return') {
      const value = cancel ? null : this.units.join('') || null
      this.clear()
      this.waiting = true
      void this.reply(client, session, prompt, value)
      return
    }
    if (key.ctrl) {
      if (key.name === 'u' || key.text === 'u') this.clear()
      return
    }
    switch (key.name) {
      case 'left':
        this.cursor = Math.max(0, this.cursor - 1)
        break
      case 'right':
        this.cursor = Math.min(this.units.length, this.cursor + 1)
        break
      case 'home':
        this.cursor = 0
        break
      case 'end':
        this.cursor = this.units.length
        break
      case 'backspace':
        if (this.cursor > 0) this.units.splice(--this.cursor, 1)
        break
      case 'delete':
        this.units.splice(this.cursor, 1)
        break
      default:
        if (key.text && !/\p{Cc}/u.test(key.text)) this.insert(key.text)
    }
  }

  private async reply(
    client: WireClient,
    session: SessionId,
    prompt: SecretPrompt,
    value: string | null,
  ): Promise<void> {
    const result = await client
      .call('turn.respond', { session, prompt: prompt.id, answer: { kind: 'secret', value } })
      .catch(() => null)
    // The wire owns prompt closure. Never retain or replay a rejected answer.
    if (!result?.accepted && this.prompt === prompt) this.waiting = false
  }
}

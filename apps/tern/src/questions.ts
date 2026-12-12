import type { Answer, ApprovalDecision, Prompt } from '@hermes/wire'
import { Composer } from './draft/composer'

// An independent editor per question. Its draft, undo stack and any pasted secrets never enter
// command history, the user's draft or the transcript.
export class Questions {
  editor = new Composer()
  index = 0
  selected = new Set<string>()
  private readonly answers: Record<string, string | string[] | null> = {}
  constructor(readonly prompt: Prompt) {}

  get current() {
    return this.prompt.kind === 'clarify' ? this.prompt.questions[this.index] : undefined
  }

  pick(option: string): Answer | null {
    if (!this.current?.multi_select) return this.next(option)
    if (!this.selected.delete(option)) this.selected.add(option)
    return null
  }

  approve(decision: ApprovalDecision): Answer | null {
    return this.prompt.kind === 'approval' && this.prompt.choices.includes(decision)
      ? { kind: 'approval', decision }
      : null
  }

  next(text = this.editor.text): Answer | null {
    if (this.prompt.kind === 'secret') return { kind: 'secret', value: text || null }
    const question = this.current
    if (!question) return null
    const chosen = [...this.selected]
    if (text.trim() && !this.selected.has(text.trim())) chosen.push(text.trim())
    this.answers[question.id] = question.multi_select && chosen.length ? chosen : (chosen[0] ?? null)
    if (this.prompt.kind === 'clarify' && this.index + 1 < this.prompt.questions.length) {
      this.selected.clear()
      this.index++
      this.editor = new Composer()
      return null
    }
    return { kind: 'clarify', answers: this.answers }
  }

  cancel(): Answer {
    switch (this.prompt.kind) {
      case 'approval':
        return { kind: 'approval', decision: 'deny' }
      case 'clarify':
        return { kind: 'clarify', answers: Object.fromEntries(this.prompt.questions.map(q => [q.id, null])) }
      case 'secret':
        return { kind: 'secret', value: null }
    }
  }
}

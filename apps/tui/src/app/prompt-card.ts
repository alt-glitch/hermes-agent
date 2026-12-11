/** Answering the prompt card: an approval's decision, a clarify's answers one question at a time. */

import type { ApprovalDecision } from '@hermes/wire'
import { approvalChoices } from '../view/overlays'
import type { App } from './app'

export class PromptCard {
  constructor(private readonly app: App) {}

  answerApproval(force?: ApprovalDecision): void {
    const prompt = this.app.prompts.current()
    const ui = this.app.promptUi
    if (prompt?.kind !== 'approval' || ui === null || this.app.session === null) return
    const choice = approvalChoices(prompt)[ui.selected]
    const decision: ApprovalDecision = force ?? (choice === 'tell' || choice === undefined ? 'deny' : choice)
    this.app.prompts.answered(prompt.id)
    this.app.syncPromptUi()
    void this.app.backend.client
      .call('turn.respond', {
        session: this.app.session,
        prompt: prompt.id,
        answer: { kind: 'approval', decision },
      })
      .catch(() => undefined)
  }

  clarifyEnter(): void {
    const prompt = this.app.prompts.current()
    const ui = this.app.promptUi
    if (prompt?.kind !== 'clarify' || ui === null) return
    const question = prompt.questions[ui.question]
    if (question === undefined) return
    let answer: string | null = null
    if (ui.typing !== null) answer = ui.typing
    else if (question.choices.length === 0) {
      ui.typing = ''
      return
    } else if (ui.selected >= question.choices.length) {
      ui.typing = ''
      return
    } else answer = question.choices[ui.selected] ?? null
    if (answer === null) return
    ui.answers.set(question.id, answer)
    ui.typing = null
    ui.selected = 0
    const next = prompt.questions.findIndex(q => !ui.answers.has(q.id))
    if (next >= 0) {
      ui.question = next
      return
    }
    void this.answerClarify(false)
  }

  switchQuestion(direction: 1 | -1): void {
    const prompt = this.app.prompts.current()
    const ui = this.app.promptUi
    if (prompt?.kind !== 'clarify' || ui === null) return
    const n = prompt.questions.length
    ui.question = (ui.question + direction + n) % n
    ui.selected = 0
    ui.typing = null
  }

  async answerClarify(cancelled: boolean): Promise<void> {
    const prompt = this.app.prompts.current()
    const ui = this.app.promptUi
    if (prompt?.kind !== 'clarify' || ui === null || this.app.session === null) return
    const answers: Record<string, string | null> = {}
    for (const question of prompt.questions)
      answers[question.id] = cancelled ? null : (ui.answers.get(question.id) ?? null)
    this.app.prompts.answered(prompt.id)
    if (!cancelled) {
      const lines = prompt.questions.map(q => `${q.question} → ${ui.answers.get(q.id) ?? '(skipped)'}`)
      const owner = prompt.call === null ? null : this.app.transcript.rowOfCall(prompt.call)
      this.app.transcript.note('clarify', lines.join('\n'), undefined, owner ?? undefined)
    }
    this.app.syncPromptUi()
    await this.app.backend.client
      .call('turn.respond', {
        session: this.app.session,
        prompt: prompt.id,
        answer: { kind: 'clarify', answers },
      })
      .catch(() => undefined)
    this.app.render()
  }
}

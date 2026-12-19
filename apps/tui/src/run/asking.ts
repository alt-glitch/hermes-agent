/**
 * Answering the open prompt from the keyboard (designer SPEC §8, main Ink's approval card): a selected
 * choice moved with ↑↓ or ←→, Enter confirms it, digits and y/n pick at once, Esc declines. A clarify
 * with several questions is asked one at a time and answered together once the last is chosen. A
 * question that takes several choices (`multi_select`) is answered as main Ink's: Space or a digit
 * ticks a choice, Enter sends the ticked ones (or the selected one when none is ticked), a typed
 * answer joins them; the answer is their JSON array, in the order they were ticked.
 */

import type { Answer, Prompt } from '@hermes/wire'
import { answerKey } from './answers'
import type { Key } from './key'

/** The approval choices in words: what each one allows (main Ink's card lists the same four). */
export const APPROVAL_WORDS: Record<string, string> = {
  once: 'allow this one time',
  session: 'allow this kind of command until you close this conversation',
  always: 'allow it from now on',
  deny: 'do not run it',
}

export interface Asked {
  /** The selected choice's index. */
  readonly selected: number
  /** For a clarify: which question is shown (0-based) of how many. */
  readonly question: number
  /** For a question that takes several choices: the ticked ones' indexes, in the order they were ticked. */
  readonly checked: readonly number[]
}

export class Asking {
  private readonly selected = new Map<string, number>()
  private readonly picked = new Map<string, Record<string, string>>()
  private readonly ticked = new Map<string, number[]>()

  state(prompt: Prompt): Asked {
    return {
      selected: this.selected.get(prompt.id) ?? 0,
      question: Object.keys(this.picked.get(prompt.id) ?? {}).length,
      checked: this.ticked.get(prompt.id) ?? [],
    }
  }

  private choices(prompt: Prompt): readonly string[] {
    if (prompt.kind === 'approval') return prompt.choices
    if (prompt.kind === 'clarify') return prompt.questions[this.state(prompt).question]?.choices ?? []
    return []
  }

  /**
   * What `k` does to `prompt`: `moved` (redraw), an answer to send, or null (the key is not for the prompt).
   * Called only while the composer is empty, so typing still writes a free answer.
   */
  key(prompt: Prompt, k: Key): Answer | 'moved' | null {
    const choices = this.choices(prompt)
    const n = choices.length
    const at = this.selected.get(prompt.id) ?? 0
    if (n > 0 && !k.ctrl && ['up', 'down', 'left', 'right'].includes(k.name)) {
      const step = k.name === 'up' || k.name === 'left' ? -1 : 1
      this.selected.set(prompt.id, (at + step + n) % n)
      return 'moved'
    }
    const enter = k.name === 'enter' || k.name === 'return'
    if (prompt.kind === 'clarify') {
      const q = prompt.questions[this.state(prompt).question]
      if (q === undefined) return null
      if (q.multi_select && n > 0) {
        const index = k.name === 'space' || k.text === ' ' ? at : Number(k.text) - 1
        if (!enter && choices[index] !== undefined) return this.tick(prompt.id, index)
        if (enter) return this.answerClarify(prompt, q.id, this.many(prompt.id, choices, [], at))
      }
      const pick = enter ? choices[at] : choices[Number(k.text) - 1]
      if (pick === undefined) return k.name === 'escape' ? { kind: 'clarify', answers: {} } : null
      return this.answerClarify(prompt, q.id, pick)
    }
    if (enter && prompt.kind === 'approval') {
      const decision = prompt.choices[at]
      return decision === undefined ? null : { kind: 'approval', decision }
    }
    return answerKey(prompt, k)
  }

  /** A free answer typed in the composer for the shown clarify question. */
  typed(prompt: Prompt, text: string): Answer | 'moved' | null {
    if (prompt.kind !== 'clarify') return null
    const q = prompt.questions[this.state(prompt).question]
    if (q === undefined) return null
    const value =
      q.multi_select && q.choices.length > 0 ? this.many(prompt.id, q.choices, [text], null) : text
    return this.answerClarify(prompt, q.id, value)
  }

  private tick(id: string, index: number): 'moved' {
    const ticked = this.ticked.get(id) ?? []
    this.ticked.set(id, ticked.includes(index) ? ticked.filter(i => i !== index) : [...ticked, index])
    return 'moved'
  }

  /** The ticked choices and `extra` as main's JSON array; with nothing ticked or typed, the selected choice. */
  private many(
    id: string,
    choices: readonly string[],
    extra: readonly string[],
    selected: number | null,
  ): string {
    const values = [
      ...(this.ticked.get(id) ?? []).flatMap(i => (choices[i] === undefined ? [] : [choices[i]])),
      ...extra.map(v => v.trim()).filter(Boolean),
    ]
    const chosen = selected === null ? undefined : choices[selected]
    return JSON.stringify(values.length > 0 || chosen === undefined ? values : [chosen])
  }

  private answerClarify(prompt: Prompt & { kind: 'clarify' }, id: string, value: string): Answer | 'moved' {
    const answers = { ...this.picked.get(prompt.id), [id]: value }
    this.ticked.delete(prompt.id)
    if (Object.keys(answers).length < prompt.questions.length) {
      this.picked.set(prompt.id, answers)
      this.selected.delete(prompt.id)
      return 'moved'
    }
    this.picked.delete(prompt.id)
    this.selected.delete(prompt.id)
    return { kind: 'clarify', answers }
  }
}

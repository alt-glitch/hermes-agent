/**
 * Answering the open prompt from the keyboard (designer SPEC §8, main Ink's approval and clarify prompts): a
 * selected choice moved with ↑↓ or ←→, Enter confirms it, digits and y/n pick at once, Esc declines.
 *
 * An approval lists the server's choices and, where deny is one, main Ink's "No, and tell Hermes what to do
 * instead": picking it holds the command while the person types the instruction in the composer; Enter steers
 * the running turn with it and denies, an empty Enter or Esc goes back to the choices. `v` turns the page of a
 * command too long for the card.
 *
 * A clarify with several questions shows one expanded at a time; Tab and Shift+Tab walk them in any order (a
 * question answered before comes back with its answer selected), an answer moves on to the next unanswered one,
 * and the answers go together once every question has one. An open question (no choices) is answered by what
 * is typed, or skipped with an empty Enter. A question that takes several choices (`multi_select`) is answered
 * as main Ink's: Space or a digit ticks a choice, Enter sends the ticked ones (or the selected one when none is
 * ticked), a typed answer joins them; the answer is their JSON array, in the order they were ticked.
 */

import type { Answer, ClarifyPrompt, Prompt } from '@hermes/wire'
import { approvalRows, type Asked, UNASKED } from '../views/card'
import { answerKey } from './answers'
import type { Key } from './key'

/** The approval choices in words: what each one allows (main Ink's card lists the same four, and "tell"). */
export const APPROVAL_WORDS: Record<string, string> = {
  once: 'allow this one time',
  session: 'allow this kind of command until you close this conversation',
  always: 'allow it from now on',
  deny: 'do not run it',
  tell: 'do not run it, and tell Hermes what to do instead',
}

export type { Asked }

/** "No, and tell Hermes…" answered: steer the running turn with `text`, then deny the call. */
export interface Told {
  readonly kind: 'tell'
  readonly text: string
}

interface State {
  selected: number
  question: number
  answers: Record<string, string>
  said: Record<string, string>
  /** A list question's ticks as answered, for a revisit. */
  picks: Record<string, number[]>
  checked: number[]
  telling: boolean
  page: number
}

const fresh = (): State => ({ ...UNASKED, answers: {}, said: {}, picks: {}, checked: [] })

export class Asking {
  private readonly states = new Map<string, State>()

  private of(prompt: Prompt): State {
    let s = this.states.get(prompt.id)
    if (s === undefined) {
      s = fresh()
      this.states.set(prompt.id, s)
    }
    return s
  }

  state(prompt: Prompt): Asked {
    const s = this.states.get(prompt.id) ?? fresh()
    return { ...s, answers: { ...s.answers }, said: { ...s.said }, checked: [...s.checked] }
  }

  private choices(prompt: Prompt): readonly string[] {
    if (prompt.kind === 'approval') return approvalRows(prompt)
    if (prompt.kind === 'clarify') return prompt.questions[this.of(prompt).question]?.choices ?? []
    return []
  }

  /**
   * What `k` does to `prompt`: `moved` (redraw), an answer to send, or null (the key is not for the prompt).
   * Called only while the composer is empty, so typing still writes a free answer.
   */
  key(prompt: Prompt, k: Key): Answer | 'moved' | null {
    const s = this.of(prompt)
    if (prompt.kind === 'approval' && s.telling) {
      if (k.name !== 'escape') return null // the instruction is typed in the composer
      s.telling = false
      return 'moved'
    }
    const choices = this.choices(prompt)
    const n = choices.length
    if (n > 0 && !k.ctrl && ['up', 'down', 'left', 'right'].includes(k.name)) {
      const step = k.name === 'up' || k.name === 'left' ? -1 : 1
      s.selected = (s.selected + step + n) % n
      return 'moved'
    }
    const enter = k.name === 'enter' || k.name === 'return'
    if (prompt.kind === 'clarify') return this.clarifyKey(prompt, s, k, enter)
    if (prompt.kind === 'approval') {
      if (!k.ctrl && (k.text === 'v' || k.text === 'V')) {
        s.page += 1
        return 'moved'
      }
      const rows = approvalRows(prompt)
      const digit = Number(k.text) - 1
      const pick = enter ? rows[s.selected] : k.ctrl || !(digit >= 0) ? undefined : rows[digit]
      if (pick === 'tell') {
        s.selected = rows.indexOf('tell')
        s.telling = true
        return 'moved'
      }
      if (pick !== undefined) return { kind: 'approval', decision: pick }
    }
    return answerKey(prompt, k)
  }

  private clarifyKey(prompt: ClarifyPrompt, s: State, k: Key, enter: boolean): Answer | 'moved' | null {
    if (k.name === 'tab' && !k.ctrl && prompt.questions.length > 1) {
      this.show(
        prompt,
        s,
        (s.question + (k.shift ? -1 : 1) + prompt.questions.length) % prompt.questions.length,
      )
      return 'moved'
    }
    const q = prompt.questions[s.question]
    if (q === undefined) return null
    const choices = q.choices
    if (k.name === 'escape') return { kind: 'clarify', answers: {} }
    if (choices.length === 0) return enter ? this.answer(prompt, s, { wire: '', said: '(skipped)' }) : null
    if (q.multi_select) {
      const index = k.name === 'space' || k.text === ' ' ? s.selected : Number(k.text) - 1
      if (!enter && !k.ctrl && choices[index] !== undefined) {
        s.checked = s.checked.includes(index) ? s.checked.filter(i => i !== index) : [...s.checked, index]
        return 'moved'
      }
      if (enter) return this.answer(prompt, s, many(choices, s.checked, [], s.selected))
    }
    const pick = enter ? choices[s.selected] : k.ctrl ? undefined : choices[Number(k.text) - 1]
    return pick === undefined ? null : this.answer(prompt, s, { wire: pick, said: pick })
  }

  /** What the person typed and sent while `prompt` is open: a free clarify answer, or the "tell" instruction. */
  typed(prompt: Prompt, text: string): Answer | Told | 'moved' | null {
    const s = this.of(prompt)
    if (prompt.kind === 'approval') {
      if (!s.telling) return null
      if (text.trim() !== '') return { kind: 'tell', text: text.trim() }
      s.telling = false
      return 'moved'
    }
    if (prompt.kind !== 'clarify') return null
    const q = prompt.questions[s.question]
    if (q === undefined) return null
    const value =
      q.multi_select && q.choices.length > 0
        ? many(q.choices, s.checked, [text], null)
        : { wire: text, said: text.trim() === '' ? '(skipped)' : text }
    return this.answer(prompt, s, value)
  }

  /** Show question `index`, its earlier answer selected (main's revisit: a choice, or the ticks of a list). */
  private show(prompt: ClarifyPrompt, s: State, index: number): void {
    s.question = index
    const q = prompt.questions[index]
    const answer = q === undefined ? undefined : s.answers[q.id]
    s.selected = 0
    s.checked = []
    if (q === undefined || answer === undefined) return
    if (q.multi_select) {
      s.checked = [...(s.picks[q.id] ?? [])]
      s.selected = s.checked[0] ?? 0
    } else s.selected = Math.max(0, q.choices.indexOf(answer))
  }

  private answer(prompt: ClarifyPrompt, s: State, value: Given): Answer | 'moved' {
    const q = prompt.questions[s.question]
    if (q !== undefined) {
      s.answers[q.id] = value.wire
      s.said[q.id] = value.said
      s.picks[q.id] = [...(value.picks ?? [])]
    }
    const ids = prompt.questions.map(x => x.id)
    const open = ids.findIndex((id, i) => i > s.question && !(id in s.answers))
    const next = open >= 0 ? open : ids.findIndex(id => !(id in s.answers))
    if (next >= 0) {
      this.show(prompt, s, next)
      return 'moved'
    }
    const answers = s.answers
    this.states.delete(prompt.id)
    return { kind: 'clarify', answers }
  }
}

/** An answer to one question: what the wire gets, how it reads under the question, a list's ticks. */
interface Given {
  readonly wire: string
  readonly said: string
  readonly picks?: readonly number[]
}

/** The ticked choices and `extra` as main's JSON array; with nothing ticked or typed, the selected choice. */
function many(
  choices: readonly string[],
  ticked: readonly number[],
  extra: readonly string[],
  selected: number | null,
): Given {
  const picks = ticked.filter(i => choices[i] !== undefined)
  const typed = extra.map(v => v.trim()).filter(Boolean)
  const chosen = selected === null ? undefined : choices[selected]
  const values =
    picks.length + typed.length > 0 || chosen === undefined
      ? [...picks.map(i => choices[i] ?? ''), ...typed]
      : [chosen]
  const kept = picks.length + typed.length > 0 || selected === null ? picks : [selected]
  return {
    wire: JSON.stringify(values),
    said: values.length > 0 ? values.join(', ') : '(skipped)',
    picks: kept,
  }
}

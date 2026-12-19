/**
 * The open prompt's card, directly above the composer (designer SPEC §8): an approval says what will
 * run (every line, a page at a time: `views/card.ts`), lists each choice on its own row with what it means,
 * marks the selected one and names its keys; a deadline counts down in the top border. A clarify with several
 * questions lists them, the shown one with its choices, each answered one with its answer; a secret is typed
 * masked in the composer.
 */

import type { ApprovalPrompt, ClarifyPrompt, Prompt } from '@hermes/wire'
import { For, Show, useContext } from 'solid-js'
import { APPROVAL_WORDS } from '../run/asking'
import { sanitize } from '../text/sanitize'
import { padEnd, truncate } from '../text/width'
import type { Theme } from '../view/theme'
import { answerText, approvalRows, type Asked, cardInner, commandPage } from '../views/card'
import { duration } from '../views/process'
import { LineView, Plain } from './line'
import { PLAIN_FG } from './surface'

export interface CardFrame {
  readonly prompt: Prompt
  readonly asked: Asked
  readonly theme: Theme
  readonly now: number
  readonly width: number
  /** The screen's height: a short screen keeps the detail to 3 rows. */
  readonly rows: number
}

function Choices(props: {
  readonly choices: readonly string[]
  readonly words: (c: string) => string
  readonly selected: number
  /** A question that takes several choices: each row says whether it is ticked (main Ink's `[x]`). */
  readonly ticked: readonly number[] | null
  readonly theme: Theme
  readonly width: number
}) {
  const t = () => props.theme
  const col = () => Math.max(8, ...props.choices.map(c => c.length)) + 2
  return (
    <For each={props.choices}>
      {(c, i) => {
        const on = () => i() === props.selected
        return (
          <LineView
            line={[
              { text: on() ? '▸ ' : '  ', style: { fg: t().accent, bold: true } },
              {
                text: padEnd(
                  `${props.ticked === null ? '' : props.ticked.includes(i()) ? '[x] ' : '[ ] '}${i() + 1} ${c}`,
                  col() + 2 + (props.ticked === null ? 0 : 4),
                ),
                style: on() ? { fg: t().accent, bold: true } : { fg: t().text },
              },
              {
                text: truncate(props.words(c), Math.max(0, props.width - col() - 8)),
                style: { fg: t().muted },
              },
            ]}
          />
        )
      }}
    </For>
  )
}

function ApprovalBody(props: {
  readonly prompt: ApprovalPrompt
  readonly frame: CardFrame
  readonly width: number
}) {
  const t = () => props.frame.theme
  const page = () => commandPage(props.prompt, props.frame.asked.page, props.frame.rows, props.width)
  return (
    <>
      <For each={page().lines}>{l => <LineView line={[{ text: l, style: { fg: t().text } }]} />}</For>
      <Show when={page().pager}>
        {pager => <LineView line={[{ text: truncate(pager(), props.width), style: { fg: t().warn } }]} />}
      </Show>
      <LineView line={[]} />
      <Choices
        choices={approvalRows(props.prompt)}
        words={c => APPROVAL_WORDS[c] ?? ''}
        selected={props.frame.asked.selected}
        ticked={null}
        theme={t()}
        width={props.width}
      />
    </>
  )
}

/** A clarify's questions: one alone as its question and choices; several as main Ink's list (✓ answered, ▸ shown). */
function ClarifyBody(props: {
  readonly prompt: ClarifyPrompt
  readonly frame: CardFrame
  readonly width: number
}) {
  const t = () => props.frame.theme
  const asked = () => props.frame.asked
  const shown = () => props.prompt.questions[asked().question]
  const choices = () => (
    <Choices
      choices={shown()?.choices ?? []}
      words={() => ''}
      selected={asked().selected}
      ticked={shown()?.multi_select === true ? asked().checked : null}
      theme={t()}
      width={props.width}
    />
  )
  return (
    <Show
      when={props.prompt.questions.length > 1}
      fallback={
        <>
          <LineView
            line={[
              {
                text: truncate(sanitize(shown()?.question ?? ''), props.width),
                style: { fg: t().label, bold: true },
              },
            ]}
          />
          {choices()}
        </>
      }
    >
      <For each={props.prompt.questions}>
        {(q, i) => {
          const answer = () => asked().answers[q.id]
          const on = () => i() === asked().question
          const mark = () => (answer() !== undefined ? '✓ ' : on() ? '▸ ' : '· ')
          return (
            <>
              <LineView
                line={[
                  { text: mark(), style: { fg: answer() !== undefined ? t().ok : t().accent, bold: true } },
                  {
                    text: truncate(sanitize(q.question), props.width - 2),
                    style: on() ? { fg: t().label, bold: true } : { fg: t().muted },
                  },
                ]}
              />
              <Show when={answer() !== undefined}>
                <LineView
                  line={[
                    {
                      text: truncate(
                        `  ${sanitize(answerText(answer() ?? '', q.multi_select))}`,
                        props.width,
                      ),
                      style: answer() === '' ? { fg: t().muted, italic: true } : { fg: t().ok },
                    },
                  ]}
                />
              </Show>
              <Show when={on()}>{choices()}</Show>
            </>
          )
        }}
      </For>
    </Show>
  )
}

export function PromptCard(props: { readonly frame: CardFrame }) {
  const plain = useContext(Plain)
  const f = () => props.frame
  const t = () => f().theme
  const p = () => f().prompt
  const left = () => {
    const pr = p()
    if (pr.kind !== 'approval' || pr.expires_at === null) return ''
    return ` · ${duration(Math.max(0, pr.expires_at - f().now))}`
  }
  const urgent = () => {
    const pr = p()
    return pr.kind === 'approval' && pr.expires_at !== null && pr.expires_at - f().now < 10
  }
  const title = () => {
    const pr = p()
    switch (pr.kind) {
      case 'approval':
        return ` ${truncate(sanitize(pr.title), f().width - 16)}${left()} `
      case 'clarify':
        return pr.questions.length > 1
          ? ` question ${f().asked.question + 1}/${pr.questions.length} `
          : ' question '
      case 'secret':
        return ` ${truncate(sanitize(pr.name), f().width - 16)} `
      default: {
        const _exhaustive: never = pr
        return _exhaustive
      }
    }
  }
  const keys = () => {
    const pr = p()
    if (pr.kind === 'approval')
      return f().asked.telling
        ? ' type what Hermes should do instead · enter denies and sends it · esc back '
        : ` ↑↓ choose · enter confirm · 1-${approvalRows(pr).length} · esc deny `
    if (pr.kind === 'clarify') {
      const q = pr.questions[f().asked.question]
      const tab = pr.questions.length > 1 ? ' · tab next question' : ''
      if (q !== undefined && q.choices.length === 0)
        return ` type an answer · enter on empty skips${tab} · esc cancel `
      return q?.multi_select === true
        ? ` ↑↓ choose · space ticks · enter sends the ticked · or type one more${tab} · esc skip `
        : ` ↑↓ choose · enter pick · or type an answer${tab} · esc skip `
    }
    return ' type it below · enter sends · esc declines '
  }
  const inner = () => cardInner(f().width)
  const body = () => {
    const pr = p()
    switch (pr.kind) {
      case 'approval':
        return <ApprovalBody prompt={pr} frame={f()} width={inner()} />
      case 'clarify':
        return <ClarifyBody prompt={pr} frame={f()} width={inner()} />
      case 'secret':
        return (
          <LineView
            line={[{ text: truncate(sanitize(pr.description), inner()), style: { fg: t().muted } }]}
          />
        )
      default: {
        const _exhaustive: never = pr
        return _exhaustive
      }
    }
  }
  return (
    <box
      border
      borderStyle="rounded"
      // NO_COLOR: the border in the terminal's own colour, like every span (O08).
      borderColor={plain ? PLAIN_FG : urgent() ? t().error : t().warn}
      title={title()}
      bottomTitle={keys()}
      width={f().width}
      flexDirection="column"
      paddingLeft={1}
      paddingRight={1}
    >
      {body()}
    </box>
  )
}

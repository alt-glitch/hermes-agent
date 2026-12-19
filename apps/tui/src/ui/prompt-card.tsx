/**
 * The open prompt's card, directly above the composer (designer SPEC §8): an approval says what will
 * run, lists each choice on its own row with what it means, marks the selected one and names its keys;
 * a deadline counts down in the top border. A clarify asks one question at a time; a secret is typed
 * masked in the composer.
 */

import type { ApprovalPrompt, Prompt } from '@hermes/wire'
import { For, Show, useContext } from 'solid-js'
import { APPROVAL_WORDS, type Asked } from '../run/asking'
import { sanitize } from '../text/sanitize'
import { padEnd, truncate } from '../text/width'
import type { Theme } from '../view/theme'
import { detailRows } from '../views/screen'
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

/** Invisible characters spelled out, so what will run is what the card shows (`\t`, a zero-width space). */
function visible(text: string): string {
  return sanitize(text.replace(/\t/g, '→   ')).replace(
    /[​-‏⁠﻿]/g,
    c => `<U+${c.codePointAt(0)?.toString(16).toUpperCase()}>`,
  )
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
  const lines = () => props.prompt.detail.split('\n')
  const max = () => detailRows(props.frame.rows)
  return (
    <>
      <For each={lines().slice(0, max())}>
        {l => <LineView line={[{ text: truncate(visible(l), props.width), style: { fg: t().text } }]} />}
      </For>
      <Show when={lines().length > max()}>
        <LineView
          line={[{ text: `… ${lines().length - max()} more lines`, style: { fg: t().muted, italic: true } }]}
        />
      </Show>
      <LineView line={[]} />
      <Choices
        choices={props.prompt.choices}
        words={c => APPROVAL_WORDS[c] ?? ''}
        selected={props.frame.asked.selected}
        ticked={null}
        theme={t()}
        width={props.width}
      />
    </>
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
    if (pr.kind === 'approval') return ` ↑↓ choose · enter confirm · 1-${pr.choices.length} · esc deny `
    if (pr.kind === 'clarify')
      return pr.questions[f().asked.question]?.multi_select === true
        ? ' ↑↓ choose · space ticks · enter sends the ticked · or type one more · esc skip '
        : ' ↑↓ choose · enter pick · or type an answer · esc skip '
    return ' type it below · enter sends · esc declines '
  }
  const inner = () => Math.max(10, f().width - 4)
  const body = () => {
    const pr = p()
    switch (pr.kind) {
      case 'approval':
        return <ApprovalBody prompt={pr} frame={f()} width={inner()} />
      case 'clarify': {
        const q = pr.questions[f().asked.question]
        return (
          <>
            <LineView
              line={[
                {
                  text: truncate(sanitize(q?.question ?? ''), inner()),
                  style: { fg: t().label, bold: true },
                },
              ]}
            />
            <Choices
              choices={q?.choices ?? []}
              words={() => ''}
              selected={f().asked.selected}
              ticked={q?.multi_select === true ? f().asked.checked : null}
              theme={t()}
              width={inner()}
            />
          </>
        )
      }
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

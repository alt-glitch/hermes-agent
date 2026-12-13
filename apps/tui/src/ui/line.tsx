/**
 * A styled line (`text/styled.ts`) as an OpenTUI text: one span per run of one style. The rows shared
 * with the transcript (a child, a process) are made once by the pure row functions in `views/`, so the
 * panel and the transcript draw the same row the same way.
 */

import { For, createContext, useContext } from 'solid-js'
import type { Line, Style } from '../text/styled'
import { attributes } from './surface'

/** `NO_COLOR`: spans carry no colour of ours (the terminal's own, O08). */
export const Plain = createContext(false)

function colours(style: Style, plain: boolean): { fg?: string; bg?: string } {
  if (plain) return {}
  return {
    ...(style.fg ? { fg: style.fg } : {}),
    ...(style.bg ? { bg: style.bg } : {}),
  }
}

export function LineView(props: { readonly line: Line }) {
  const plain = useContext(Plain)
  return (
    <text wrapMode="none" height={1} flexShrink={0}>
      <For each={props.line}>
        {s => <span style={{ ...colours(s.style, plain), attributes: attributes(s.style) }}>{s.text}</span>}
      </For>
    </text>
  )
}

export function Lines(props: { readonly lines: readonly Line[] }) {
  return <For each={props.lines}>{line => <LineView line={line} />}</For>
}

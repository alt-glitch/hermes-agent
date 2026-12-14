/**
 * The terminal UI's Solid tree. The transcript is one surface that owns its drawing (only the visible
 * window is laid out, whatever the session's length); the views around it are Solid components
 * drawn over the rows the screen leaves to them. `TerminalApp` stays the one place state changes: each
 * of its frames sets the signals here, and Solid redraws what read them.
 */

import type { CliRenderer } from '@opentui/core'
import { extend, render } from '@opentui/solid'
import { Show, createSignal } from 'solid-js'
import { HelpBox, type HelpFrame } from './help'
import { Plain } from './line'
import { Surface } from './surface'
import { PromptCard, type CardFrame } from './prompt-card'
import { SwitcherPanel, type SwitcherFrame } from './switcher'
import { WorkPanelView, type WorkFrame } from './work-panel'

extend({ hermes_surface: Surface })

declare module '@opentui/solid' {
  interface OpenTUIComponents {
    hermes_surface: typeof Surface
  }
}

/** What is drawn over the transcript's rows, and where those rows are. */
export interface Over {
  readonly top: number
  readonly work: WorkFrame | null
  readonly sessions: SwitcherFrame | null
  /** The open prompt's card and the row it starts at. */
  readonly card: { readonly top: number; readonly frame: CardFrame } | null
  /** The `?` quick help and the row it starts at. */
  readonly help: { readonly top: number; readonly frame: HelpFrame } | null
}

export interface Ui {
  readonly surface: Surface
  over(value: Over): void
}

export function Root(props: {
  readonly plain: boolean
  readonly over: () => Over
  readonly surface: (s: Surface) => void
}) {
  return (
    <Plain.Provider value={props.plain}>
      <box width="100%" height="100%">
        <hermes_surface ref={props.surface} position="absolute" left={0} top={0} width="100%" height="100%" />
        <Show when={props.over().work}>
          {work => (
            <box
              position="absolute"
              left={0}
              top={props.over().top}
              width={work().width}
              height={work().height}
            >
              <WorkPanelView frame={work()} />
            </box>
          )}
        </Show>
        <Show when={props.over().sessions}>
          {sessions => (
            <box position="absolute" left={0} top={props.over().top}>
              <SwitcherPanel frame={sessions()} />
            </box>
          )}
        </Show>
        <Show when={props.over().help}>
          {help => (
            <box position="absolute" left={0} top={help().top}>
              <HelpBox frame={help().frame} />
            </box>
          )}
        </Show>
        <Show when={props.over().card}>
          {card => (
            <box position="absolute" left={0} top={card().top}>
              <PromptCard frame={card().frame} />
            </box>
          )}
        </Show>
      </box>
    </Plain.Provider>
  )
}

export async function mount(renderer: CliRenderer, plain: boolean): Promise<Ui> {
  const [over, setOver] = createSignal<Over>({ top: 0, work: null, sessions: null, card: null, help: null })
  let surface: Surface | undefined
  await render(
    () => (
      <Root
        plain={plain}
        over={over}
        surface={s => {
          surface = s
          s.plain = plain
        }}
      />
    ),
    renderer,
  )
  if (surface === undefined) throw new Error('the transcript surface was not mounted')
  const mounted = surface
  return { surface: mounted, over: setOver }
}

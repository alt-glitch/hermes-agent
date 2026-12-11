/**
 * The program the requirement tests drive: the smallest one on `term/` and `text/` that shows what
 * the terminal-requirements table looks at (`notes/plans/terminal.md` section 3).
 *
 * Row 0 says it is ready, with its pid (a test signals it) and one coloured word (the colour rows,
 * drawn at the depth the environment gives, decided once at start).
 * Rows 1-3 draw hostile text as a transcript would: a raw OSC 8 link, an unterminated one, raw CSI
 * and OSC title sequences, each followed by a marker that must stay visible. Then what was
 * submitted; above the last row the draft's code points in hex (ASCII, so a terminal that draws a
 * cluster at another width cannot garble what a test reads); on the last row the composer: `❯ ` and
 * the draft, a newline drawn as `⏎`.
 *
 * Keys: text and pastes go into the draft, Enter submits it, Backspace removes the last grapheme,
 * a lone Esc clears the draft, Ctrl+Q quits. Every other key, chord, report and reply is ignored,
 * so anything a terminal sends that is not typing must leave the draft as it was.
 */

import { colorDepth } from '../../src/term/color'
import type { InputEvent } from '../../src/term/input'
import { Frame, paint } from '../../src/term/screen'
import { Terminal } from '../../src/term/terminal'
import { sanitize } from '../../src/text/sanitize'
import { span } from '../../src/text/styled'
import { graphemes } from '../../src/text/width'

const HOSTILE = [
  'link: \x1b]8;;http://evil.example/phish\x07docs.python.org\x1b]8;;\x07 AFTER-LINK',
  'open: \x1b]8;;http://evil.example/open AFTER-OPEN',
  'csi: \x1b[2J\x1b[3J-INJECTED \x1b]0;PWNED\x07 \x9b31m AFTER-CSI',
]

const depth = colorDepth(process.env)
const term = new Terminal({ stdin: process.stdin, stdout: process.stdout })
const sent: string[] = []
let draft = ''
let previous: Frame | null = null
let scheduled = false

function draw(): void {
  scheduled = false
  const frame = new Frame(term.cols, term.rows)
  frame.put(0, 0, [
    span(`REQ-PROBE READY pid=${process.pid} `),
    span('colour', { fg: '#ff8800', bold: true }),
  ])
  HOSTILE.forEach((text, i) => frame.put(1 + i, 0, [span(sanitize(text))]))
  const room = Math.max(0, term.rows - 6)
  sent.slice(-room).forEach((text, i) => frame.put(4 + i, 0, [span(`sent: ${text}`)]))
  const codes = Array.from(draft, c => (c.codePointAt(0) ?? 0).toString(16)).join(' ')
  frame.put(term.rows - 2, 0, [span(`codes:${codes === '' ? '' : ` ${codes}`}`)])
  const shown = `❯ ${draft.replace(/\n/g, '⏎')}`
  const end = frame.put(term.rows - 1, 0, [span(shown)])
  frame.cursor = { row: term.rows - 1, col: Math.min(end, term.cols - 1) }
  term.write(paint(previous, frame, depth))
  previous = frame
}

function redraw(): void {
  if (scheduled) return
  scheduled = true
  setImmediate(draw)
}

function input(event: InputEvent): void {
  switch (event.kind) {
    case 'paste':
      draft += event.text
      return
    case 'key':
      if (event.name === 'char' && event.ctrl && event.text === 'q') {
        term.leave()
        process.exit(0)
      }
      if (event.ctrl || event.alt || event.meta) return
      if (event.name === 'char') draft += event.text
      else if (event.name === 'enter') {
        sent.push(draft.replace(/\n/g, '⏎'))
        draft = ''
      } else if (event.name === 'backspace') draft = graphemes(draft).slice(0, -1).join('')
      else if (event.name === 'escape') draft = ''
      return
    case 'mouse':
    case 'focus':
    case 'reply':
      return
    default: {
      const unhandled: never = event
      return unhandled
    }
  }
}

term.enter(
  events => {
    for (const event of events) input(event)
    redraw()
  },
  () => {
    previous = null
    redraw()
  },
)
draw()

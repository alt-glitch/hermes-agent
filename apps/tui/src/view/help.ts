/**
 * `/help`: a boxed panel in the transcript with the commands by category, the TUI's own section
 * and the hotkeys (`INVENTORY.md` §6.4). The strings are main's help text, carried as content.
 */

import type { Command } from '@hermes/wire'
import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate } from '../text/width'
import type { Theme } from './theme'

const s = (text: string, style: Style = {}): Span => ({ text, style })

export const HOTKEYS: readonly (readonly [string, string])[] = [
  ['Ctrl+C', 'copy selection / clear draft / interrupt / exit'],
  ['Ctrl+D', 'exit'],
  ['Ctrl+G / Alt+G', 'open $EDITOR (Alt+G fallback for VSCode/Cursor)'],
  ['Ctrl+L', 'redraw / repaint'],
  ['Alt+V / /paste', 'paste text; /paste attaches clipboard image'],
  ['Esc Esc', 'discard draft (recall with ↑)'],
  ['Esc Esc', 'empty composer, idle: Esc then Esc browses earlier prompts to edit (/rewind)'],
  ['Tab', 'apply completion'],
  ['↑/↓', 'completions / queue edit / history'],
  ['Ctrl+X', 'open live session switcher (deletes queued message while editing)'],
  ['Ctrl+T', 'expand live agents (keeps your draft)'],
  ['Ctrl+P', 'expand / collapse a pasted-text chip (sent pastes when the composer has none)'],
  ['Ctrl+R / F7', 'collapse / restore live agent preview'],
  ['Ctrl+O', 'open model picker (keeps your draft; applies to next turn mid-stream)'],
  ['Ctrl+A/E', 'home / end of line'],
  ['Ctrl+Z / Ctrl+Y', 'undo / redo input edits'],
  ['Ctrl+W', 'delete word'],
  ['Ctrl+U/K', 'kill to line start / end (repeat across lines)'],
  ['Ctrl+←/→', 'jump word'],
  ['Home/End', 'start / end of line'],
  ['Shift+Enter / Alt+Enter', 'insert newline'],
  ['\\+Enter', 'multi-line continuation (fallback)'],
  ['!<cmd>', 'run a shell command (e.g. !ls, !git status)'],
  ['{!<cmd>}', 'interpolate shell output inline (e.g. "branch is {!git branch --show-current}")'],
]

export interface PanelSection {
  readonly title: string
  readonly rows: readonly (readonly [string, string])[]
}

/** A round-bordered panel: centred bold title, bold accent section titles, `key` padded to 20. */
export function panel(theme: Theme, title: string, sections: readonly PanelSection[], width: number): Line[] {
  const inner = width - 6
  const border = { fg: theme.border }
  const framed = (line: Line): Line => {
    const used = textWidth(line.map(x => x.text).join(''))
    return [
      s('│', border),
      s('  '),
      ...line,
      s(' '.repeat(Math.max(0, inner - used))),
      s('  '),
      s('│', border),
    ]
  }
  const body: Line[] = []
  const pad = Math.max(0, inner - textWidth(title)) >> 1
  body.push([s(' '.repeat(pad)), s(title, { fg: theme.primary, bold: true })], [])
  sections.forEach((section, i) => {
    if (i > 0) body.push([])
    body.push([s(section.title, { fg: theme.accent, bold: true })])
    for (const [key, value] of section.rows) {
      body.push([
        s(padEnd(key, 20), { fg: theme.label }),
        s(truncate(value, Math.max(1, inner - 20)), { fg: theme.text }),
      ])
    }
  })
  return [
    [s(`╭${'─'.repeat(width - 2)}╮`, border)],
    framed([]),
    ...body.map(framed),
    framed([]),
    [s(`╰${'─'.repeat(width - 2)}╯`, border)],
  ]
}

export function helpSections(commands: readonly Command[]): PanelSection[] {
  const byCategory = new Map<string, [string, string][]>()
  let skills = 0
  for (const command of commands) {
    if (command.category === 'Skills') {
      skills += 1
      continue
    }
    const rows = byCategory.get(command.category) ?? []
    rows.push([`/${command.name}`, command.description])
    byCategory.set(command.category, rows)
  }
  const sections: PanelSection[] = [...byCategory].map(([title, rows]) => ({ title, rows }))
  if (skills > 0)
    sections.push({ title: 'Skills', rows: [[`${skills} skill commands available — /skills to browse`, '']] })
  sections.push({ title: 'Hotkeys', rows: HOTKEYS })
  return sections
}

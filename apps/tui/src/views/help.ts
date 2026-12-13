/**
 * The quick help a lone `?` in an empty composer shows above it (main's Ink `HelpHint`): the common commands and
 * this terminal's keys, in a box; Backspace takes the `?` away and the box with it. `/help` is the full list.
 */

import type { StringKey, Strings } from '../strings'
import type { Line, Span, Style } from '../text/styled'
import { padEnd, textWidth, truncate } from '../text/width'
import type { Theme } from '../view/theme'

const sp = (text: string, style: Style = {}): Span => ({ text, style })

const COMMANDS: readonly (readonly [string, StringKey])[] = [
  ['/help', 'help.commands.help'],
  ['/new', 'help.commands.clear'],
  ['/resume', 'help.commands.resume'],
  ['/find', 'own.find'],
  ['/verbose details', 'help.commands.details'],
  ['/copy', 'help.commands.copy'],
  ['/quit', 'help.commands.quit'],
]

const KEYS: readonly (readonly [string, StringKey])[] = [
  ['Ctrl+C', 'hints.ctrlCMac'],
  ['Ctrl+D', 'hints.exit'],
  ['Ctrl+F', 'own.find'],
  ['Ctrl+X', 'own.sessions'],
  ['Ctrl+B', 'own.work'],
  ['Ctrl+R', 'own.history'],
  ['Ctrl+O', 'own.details'],
  ['Ctrl+G / Alt+G', 'hints.openEditor'],
  ['Esc Esc', 'own.takeBack'],
  ['Tab', 'hints.applyCompletion'],
  ['↑/↓', 'hints.arrows'],
  ['Shift+Enter / Alt+Enter', 'hints.newline'],
  ['Ctrl+P', 'hints.pasteExpand'],
  ['Ctrl+_ / Ctrl+Y', 'hints.undoRedo'],
  ['Ctrl+W', 'hints.deleteWord'],
  ['Ctrl+U/K', 'hints.killLine'],
  ['Ctrl+Z', 'own.suspend'],
]

/** The box, at most *width* cells wide and *height* rows tall (keys past the room are left out). */
export function helpRows(t: Theme, s: Strings, width: number, height: number): Line[] {
  const label = Math.max(...[...COMMANDS, ...KEYS].map(([k]) => textWidth(k))) + 2
  const inner = Math.max(20, Math.min(width - 4, 96))
  const b: Style = { fg: t.border }
  const row = (spans: Span[]): Line => {
    const used = spans.reduce((n, x) => n + textWidth(x.text), 0)
    return [sp('│ ', b), ...spans, sp(' '.repeat(Math.max(0, inner - used)) + ' │', b)]
  }
  const entry = ([k, v]: readonly [string, StringKey]): Line =>
    row([sp(padEnd(k, label), { fg: t.label }), sp(truncate(s.t(v), inner - label), { fg: t.muted })])
  const head = [sp(s.t('help.quickHelp'), { fg: t.accent, bold: true })]
  const tail = truncate(s.t('help.quickHelpTail'), inner - textWidth(s.t('help.quickHelp')))
  const top: Line[] = [
    [sp('╭' + '─'.repeat(inner + 2) + '╮', b)],
    row([...head, sp(tail, { fg: t.muted })]),
    row([]),
    row([sp(s.t('help.commonCommands'), { fg: t.accent, bold: true })]),
    ...COMMANDS.map(entry),
    row([]),
    row([sp(s.t('help.hotkeys'), { fg: t.accent, bold: true })]),
  ]
  const room = Math.max(0, height - top.length - 1)
  return [...top, ...KEYS.slice(0, room).map(entry), [sp('╰' + '─'.repeat(inner + 2) + '╯', b)]]
}

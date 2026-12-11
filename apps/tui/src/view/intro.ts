/**
 * The intro at the top of the transcript: the banner (logo, compact rule or a two-line title by
 * width) and, once the backend has answered, the session panel (caduceus, model, cwd, session id,
 * tools, skills, the footer). `INVENTORY.md` §2.
 */

import type { Line, Span, Style } from '../text/styled'
import { textWidth, truncate } from '../text/width'
import { CADUCEUS, CADUCEUS_ROWS, LOGO, LOGO_ROWS } from './art'
import type { Theme } from './theme'

export interface Toolset {
  readonly name: string
  readonly tools: readonly string[]
}

export interface IntroFacts {
  /** "v1.2.3 (2026.9.24)" as the header shows it, or null before the backend answered. */
  readonly version: string | null
  readonly model: string | null
  readonly cwd: string
  readonly session: string | null
  readonly toolsets: readonly Toolset[] | null
  readonly skills: readonly Toolset[] | null
  readonly systemPromptChars: number
}

const TAGLINE = 'Nous Research · Messenger of the Digital Gods'
const TAG_MID = 'Messenger of the Digital Gods'
const TAG_TINY = 'Nous Research'

function slot(theme: Theme, n: number | undefined): string {
  return [theme.primary, theme.accent, theme.border, theme.muted][n ?? 3] ?? theme.muted
}

const lineWidth = (line: Line): number => textWidth(line.map(span => span.text).join(''))

const clip = (s: string, w: number): string => (w <= 0 ? '' : textWidth(s) > w ? truncate(s, w) : s)

function centerIn(s: string, w: number): string {
  const f = clip(s, w)
  const slack = Math.max(0, w - textWidth(f))
  const left = slack >> 1
  return `${' '.repeat(left)}${f}${' '.repeat(slack - left)}`
}

function ruleIn(label: string, w: number): string {
  const f = clip(label, Math.max(1, w - 4))
  const slack = Math.max(0, w - textWidth(f) - 2)
  const left = slack >> 1
  return `${'─'.repeat(left)} ${f} ${'─'.repeat(slack - left)}`
}

const plain = (text: string, style: Style = {}): Span => ({ text, style })

/** The banner for a terminal `cols` wide (`cols - 2` usable). */
export function banner(cols: number, theme: Theme): Line[] {
  const width = cols - 2
  const logo: readonly Line[] =
    theme.logo ?? LOGO.map((row, i) => [plain(row, { fg: slot(theme, LOGO_ROWS[i]) })])
  const logoWidth = Math.max(...logo.map(lineWidth))
  if (width < 34) return []
  if (width >= logoWidth + 2) {
    return [...logo, [plain(`☤ ${TAGLINE}`, { fg: theme.muted })], []]
  }
  if (width >= 58) {
    const w = Math.max(28, width - 4)
    return [
      [plain(ruleIn(theme.agentName, w), { fg: theme.primary })],
      [plain(centerIn(TAGLINE, w), { fg: theme.muted })],
      [plain('─'.repeat(w), { fg: theme.primary })],
      [],
    ]
  }
  const name = width >= 52 ? theme.agentName : 'Hermes'
  const tag = width >= 64 ? TAGLINE : width >= 46 ? TAG_MID : TAG_TINY
  return [
    [plain(`☤ ${name}`, { fg: theme.primary, bold: true })],
    [plain(`☤ ${tag}`, { fg: theme.muted })],
    [],
  ]
}

function accordion(theme: Theme, open: boolean, title: string, count: string, suffix: string): Line {
  return [
    plain(open ? '▾ ' : '▸ ', { fg: theme.accent }),
    plain(title, { fg: theme.accent, bold: true }),
    ...(count || suffix ? [plain(`${count}${suffix}`, { fg: theme.muted })] : []),
  ]
}

const SHOWN_SETS = 8

function toolRows(theme: Theme, sets: readonly Toolset[], width: number): Line[] {
  const rows: Line[] = sets.slice(0, SHOWN_SETS).map(set => {
    const name = set.name.replace(/_tools$/, '')
    const head = `${name}: `
    return [
      plain(head, { fg: theme.label }),
      plain(clip(set.tools.join(', '), width - textWidth(head)), { fg: '#dcbf74' }),
    ]
  })
  if (sets.length > SHOWN_SETS)
    rows.push([plain(`(and ${sets.length - SHOWN_SETS} more toolsets…)`, { fg: theme.muted })])
  return rows
}

function infoColumn(theme: Theme, facts: IntroFacts, width: number, wide: boolean): Line[] {
  const rows: Line[] = []
  if (wide) {
    const header = `${theme.agentName}${facts.version === null ? '' : ` ${facts.version}`}`
    rows.push([plain(centerIn(header, width).trimEnd(), { fg: theme.primary, bold: true })], [])
  } else {
    rows.push(...identity(theme, facts, width), [])
  }
  const toolsets = facts.toolsets ?? []
  const tools = toolsets.reduce((n, s) => n + s.tools.length, 0)
  const skills = (facts.skills ?? []).reduce((n, s) => n + s.tools.length, 0)
  const categories = facts.skills?.length ?? 0
  rows.push([], accordion(theme, true, 'Available Tools', '', ''), ...toolRows(theme, toolsets, width))
  rows.push(
    [],
    accordion(
      theme,
      false,
      'Available Skills',
      ` (${skills})`,
      categories > 0 ? ` in ${categories} ${categories === 1 ? 'category' : 'categories'}` : '',
    ),
  )
  if (facts.systemPromptChars > 0) {
    rows.push(
      [],
      accordion(
        theme,
        false,
        'System Prompt',
        '',
        ` — ${facts.systemPromptChars.toLocaleString('en-US')} chars`,
      ),
    )
  }
  rows.push([
    plain(`${tools} tools · ${skills} skills · `, { fg: theme.text }),
    plain('/help for commands', { fg: theme.muted }),
  ])
  return rows
}

function identity(theme: Theme, facts: IntroFacts, width: number): Line[] {
  const model = (facts.model ?? '').split('/').pop() ?? ''
  const rows: Line[] = [
    [plain(clip(model, width), { fg: theme.accent }), plain(' · Nous Research', { fg: theme.muted })],
    [plain(clip(facts.cwd, width), { fg: theme.muted })],
  ]
  if (facts.session !== null) {
    rows.push([
      plain('Session: ', { fg: theme.sessionLabel }),
      plain(facts.session, { fg: theme.sessionBorder }),
    ])
  }
  return rows
}

/** The session panel, `width` cells wide (the transcript's content width). */
export function sessionPanel(theme: Theme, facts: IntroFacts, width: number): Line[] {
  const cols = Math.max(20, width)
  const heroArt: readonly Line[] =
    theme.hero ?? CADUCEUS.map((row, i) => [plain(row, { fg: slot(theme, CADUCEUS_ROWS[i]) })])
  const art = Math.max(...heroArt.map(lineWidth))
  const leftW = Math.min(art + 4, Math.floor(cols * 0.4))
  const wide = cols >= 90 && leftW + 40 < cols
  const w = Math.max(20, wide ? cols - leftW - 14 : cols - 12)
  const inner = width - 2 - 4
  let body: Line[]
  if (wide) {
    const hero: Line[] = [...heroArt, ...identity(theme, facts, leftW)]
    const info = infoColumn(theme, facts, w, true)
    body = Array.from({ length: Math.max(hero.length, info.length) }, (_, i) => {
      const left = hero[i] ?? []
      const pad = leftW + 2 - textWidth(left.map(s => s.text).join(''))
      return [...left, plain(' '.repeat(Math.max(0, pad))), ...(info[i] ?? [])]
    })
  } else {
    body = infoColumn(theme, facts, w, false)
  }
  const border = { fg: theme.border }
  const framed = (line: Line): Line => {
    const used = textWidth(line.map(s => s.text).join(''))
    return [
      plain('│', border),
      plain('  '),
      ...line,
      plain(' '.repeat(Math.max(0, inner - used))),
      plain('  '),
      plain('│', border),
    ]
  }
  return [
    [plain(`╭${'─'.repeat(width - 2)}╮`, border)],
    framed([]),
    ...body.map(framed),
    framed([]),
    [plain(`╰${'─'.repeat(width - 2)}╯`, border)],
    [],
  ]
}

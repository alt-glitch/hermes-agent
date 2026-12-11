// Main's random picks, by call site (README: "Random picks").
//
// main's renderer draws a few texts with Math.random: the composer's resting placeholder, the
// classic intro line, the search field's hint. The judge seeds Math.random per page load, so main's
// picks are fixed, but they depend on how many other draws main made first, which another renderer
// cannot reproduce. So during a main run the judge records, for each capture, the value each named
// call site last drew on the captured page before it: the value behind the text on screen. The
// `new` target hands those to the renderer by site name (../new/target.ts).
//
// A call site is found by its text in main's production bundle: Math.random's caller frame
// (`<file>:<line>:<column>`) must fall inside one of SITES' matches. Each pattern matches exactly
// once in main's build (checked when the table is built).

import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

/** Per capture: per named site, the value main's shown pick was drawn with. */
export type CapturePicks = Record<string, Record<string, number>>

const SITES: { site: string; pattern: RegExp }[] = [
  // composer-utils.ts `pickPlaceholder`: the composer's resting placeholder.
  { pattern: /[A-Za-z_$][\w$]*=([A-Za-z_$])=>\1\[Math\.floor\(Math\.random\(\)\*\1\.length\)\]/g, site: 'composer.placeholder' },
  // components/chat/intro.tsx `Intro`: the mount seed that picks the intro line.
  { pattern: /function [A-Za-z_$][\w$]*\(\)\{return Math\.floor\(Math\.random\(\)\*1e5\)\}/g, site: 'intro.seed' },
  // components/ui/search-field.tsx: the rotating hint's start.
  { pattern: /useState\)\(\(\)=>Math\.floor\(Math\.random\(\)\*4096\)\)/g, site: 'search.hint' }
]

/** Where a site's text sits in a bundle file: 1-based line, 1-based columns [from, to]. */
export interface SiteSpan {
  site: string
  file: string
  line: number
  from: number
  to: number
}

export function siteTable(dist: string): SiteSpan[] {
  const dir = join(dist, 'assets')
  const spans: SiteSpan[] = []

  for (const file of readdirSync(dir).filter(name => name.endsWith('.js'))) {
    const text = readFileSync(join(dir, file), 'utf8')

    for (const { pattern, site } of SITES) {
      for (const match of text.matchAll(pattern)) {
        const before = text.slice(0, match.index)
        const line = before.split('\n').length
        const from = match.index - before.lastIndexOf('\n')
        spans.push({ file: `assets/${file}`, from, line, site, to: from + match[0].length })
      }
    }
  }

  for (const { site } of SITES) {
    const count = spans.filter(span => span.site === site).length

    if (count !== 1) {
      throw new Error(`main's bundle has ${count} matches for the random pick ${site}; expected 1`)
    }
  }

  return spans
}

/**
 * Runs in main's page after the determinism script: wraps the seeded Math.random and reports each
 * draw whose caller is a named site through the `__judgeDraw` binding.
 */
export function installDrawRecorder(spans: SiteSpan[]): void {
  const w = window as unknown as Record<string, unknown>
  const seeded = Math.random
  const frame = /\/(assets\/[^/:)]+):(\d+):(\d+)\)?$/

  Math.random = () => {
    const value = seeded()
    const caller = (new Error().stack ?? '').split('\n')[2] ?? ''
    const at = frame.exec(caller.trim())

    if (at) {
      const line = Number(at[2])
      const column = Number(at[3])
      const span = spans.find(item => item.file === at[1] && item.line === line && column >= item.from && column <= item.to)

      if (span) {
        void (w.__judgeDraw as ((site: string, value: number) => void) | undefined)?.(span.site, value)
      }
    }

    return value
  }
}

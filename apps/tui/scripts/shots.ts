// Render the design's screens (and their alternatives) headlessly: text and ANSI frames.
// bun --no-install apps/tui/scripts/shots.ts OUT_DIR
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { parseRecording, render, toAnsi, toText, type FrameOptions } from '../src/headless/frames'
import { DAY, NIGHT } from '../src/views/palette'
import type { Look } from '../src/views/screen'
import { measureWith } from '../src/text/width'
import { rendererMeasure } from '../src/ui/measure'

measureWith(rendererMeasure)

const out = process.argv[2] ?? 'shots'
mkdirSync(out, { recursive: true })
const rec = parseRecording(readFileSync(join(import.meta.dir, '../tests/fixtures/demo-session.json'), 'utf8'))
const settled = { ...rec, events: [], now: rec.now }
const base: Look = { theme: NIGHT, density: 'comfortable', toolLines: 3, status: 'line' }
const sessions = [
  ['Session list is slow with thousands of sessions', 'now · 13 msgs · hermes-agent'],
  ['Redact connector output before it reaches the log', 'yesterday · 212 msgs · hermes-portal'],
  ['Audit deleted optional skills', 'yesterday · 96 msgs · hermes-portal'],
  ['Check storage space on the build VM', '2d ago · 41 msgs · build-vm'],
  ['Gmail connector 403 forbidden', '3d ago · 388 msgs · hermes-portal'],
  ['Review open PRs and summarize', 'Dec 3 · 57 msgs · hermes'],
  ['日本語のドキュメントを翻訳 🚀', 'Dec 1 · 23 msgs · docs'],
  ['Why does resume lose the last tool result?', 'Nov 28 · 3,595 msgs · hermes-agent'],
].map(([label, detail]) => ({ label: label ?? '', detail: detail ?? '' }))
const shots: [string, FrameOptions, typeof rec][] = [
  ['01-conversation-live', { cols: 100, rows: 32, look: base }, rec],
  ['02a-density-comfortable', { cols: 100, rows: 32, look: base }, settled],
  ['02b-density-compact', { cols: 100, rows: 32, look: { ...base, density: 'compact' } }, settled],
  ['03a-tools-folded-3', { cols: 100, rows: 40, look: base, scroll: 14 }, settled],
  ['03b-tools-one-line', { cols: 100, rows: 40, look: { ...base, toolLines: 0 }, scroll: 4 }, settled],
  ['03c-tools-folded-8', { cols: 100, rows: 40, look: { ...base, toolLines: 8 }, scroll: 30 }, settled],
  ['04a-status-footer', { cols: 100, rows: 24, look: base }, rec],
  ['04b-status-header', { cols: 100, rows: 24, look: { ...base, status: 'header' } }, rec],
  [
    '05-completion',
    {
      cols: 100,
      rows: 24,
      look: base,
      draft: '/co',
      completions: [
        { name: '/compress', description: 'Summarize older messages to free context' },
        { name: '/copy', description: 'Copy the last reply (or reply N) to the clipboard' },
      ],
    },
    settled,
  ],
  [
    '06a-switcher-popup',
    {
      cols: 100,
      rows: 32,
      look: base,
      picker: { title: 'sessions', items: sessions, index: 0, filter: '', style: 'popup' },
    },
    settled,
  ],
  [
    '06b-switcher-panel',
    {
      cols: 100,
      rows: 32,
      look: base,
      picker: {
        title: 'sessions  ·  type to search all messages',
        items: sessions,
        index: 1,
        filter: 'conn',
        style: 'panel',
      },
    },
    settled,
  ],
  ['07-light-theme', { cols: 100, rows: 32, look: { ...base, theme: DAY } }, rec],
  ['08-narrow-60', { cols: 60, rows: 30, look: base }, rec],
]
for (const [name, o, r] of shots) {
  const s = render(r, o)
  writeFileSync(join(out, `${name}.txt`), toText(s, o.cols, o.rows))
  writeFileSync(join(out, `${name}.ans`), toAnsi(s, o.cols, o.rows))
}
process.stdout.write(`${shots.length} screens in ${out}\n`)

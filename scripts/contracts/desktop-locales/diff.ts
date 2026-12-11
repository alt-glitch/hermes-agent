#!/usr/bin/env bun
// Compares two dumps (dump-main.ts / dump-new.ts format; either may be gzipped). Prints the
// counts, then every differing row (up to 40 per side); exits 1 when the dumps differ.
//
//   bun scripts/contracts/desktop-locales/diff.ts <golden.tsv[.gz]> <new.tsv[.gz]>

import { gunzipSync } from 'node:zlib'

const [a, b] = process.argv.slice(2)
if (!a || !b) throw new Error('usage: diff.ts <golden.tsv[.gz]> <new.tsv[.gz]>')

async function lines(path: string): Promise<string[]> {
  const raw = new Uint8Array(await Bun.file(path).arrayBuffer())
  return new TextDecoder()
    .decode(path.endsWith('.gz') ? gunzipSync(raw) : raw)
    .split('\n')
    .filter(Boolean)
}

const [left, right] = await Promise.all([lines(a), lines(b)])
const inRight = new Set(right)
const inLeft = new Set(left)
const onlyLeft = left.filter(l => !inRight.has(l))
const onlyRight = right.filter(l => !inLeft.has(l))

const col = (rows: string[], i: number) => new Set(rows.map(r => r.split('\t')[i]))
const called = left.filter(r => r.split('\t')[3] !== '-')
console.log(
  `golden: ${left.length} rows, ${col(left, 0).size} keys, ${col(left, 1).size} locales, ${col(left, 2).size} shells, ` +
    `${new Set(called.map(r => r.split('\t')[0])).size} keys called with arguments (${called.length} rows)`
)
console.log(`new:    ${right.length} rows`)
console.log(`only in golden: ${onlyLeft.length}; only in new: ${onlyRight.length}`)
for (const l of onlyLeft.slice(0, 40)) console.log(`< ${l}`)
for (const l of onlyRight.slice(0, 40)) console.log(`> ${l}`)
process.exit(onlyLeft.length || onlyRight.length ? 1 : 0)

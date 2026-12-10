#!/usr/bin/env bun
// Writes locales/_keys.desktop.json, the key set desktop language packs (`<lang>.desktop.yaml`)
// are validated against, from apps/desktop/locales/en.json: every leaf's dotted key, sorted, a
// list as one leaf. Feature-local copy (`features.*`) and plugin copy (`plugins.*`) are not part
// of the pack surface, as in `main`.
//
//   bun scripts/contracts/desktop-locales/keys.ts           write it
//   bun scripts/contracts/desktop-locales/keys.ts --check   exit 1 if the committed file differs

const repo = `${import.meta.dir}/../../..`
const target = `${repo}/locales/_keys.desktop.json`
const NOT_IN_PACKS = new Set(['features', 'plugins'])

type Tree = { [k: string]: string | string[] | Tree }
const en = (await Bun.file(`${repo}/apps/desktop/locales/en.json`).json()) as { messages: Tree }

const keys: string[] = []
const walk = (node: Tree, prefix: string) => {
  for (const [k, v] of Object.entries(node)) {
    if (!prefix && NOT_IN_PACKS.has(k)) continue
    if (typeof v === 'string' || Array.isArray(v)) keys.push(prefix + k)
    else walk(v, `${prefix}${k}.`)
  }
}
walk(en.messages, '')
keys.sort()
const rendered = `${JSON.stringify({ surface: 'desktop', keys }, null, 2)}\n`

if (process.argv.includes('--check')) {
  const current = await Bun.file(target).text()
  if (current !== rendered) {
    console.error(`${target} differs from the keys of apps/desktop/locales/en.json`)
    process.exit(1)
  }
  console.log(`verified ${keys.length} keys`)
} else {
  await Bun.write(target, rendered)
  console.log(`wrote ${keys.length} keys to ${target}`)
}

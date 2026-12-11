/**
 * A scenario is data: the model's script, the config, the terminal size, and the steps a user
 * takes. A `snap` step names a screen to keep; everything else drives the program.
 */

export type Pattern = string | RegExp

export type Step =
  /** Type keys, one write per character or named key (`<enter>`), `gap` ms apart (default 25). */
  | { readonly keys: string; readonly gap?: number }
  /** Paste text the way a terminal with bracketed paste delivers it. */
  | { readonly paste: string }
  | { readonly resize: readonly [number, number] }
  /** Wait until the screen shows the pattern. */
  | { readonly wait: Pattern; readonly timeout?: number }
  | { readonly pause: number }
  /** Stop the program and start it again in the same home with these arguments. */
  | { readonly relaunch: readonly string[] }
  /**
   * Keep the screen. `until` must show first; then the screen (normalized) must stay the same for
   * `settle` ms (default 600). `racy` screens depend on timing (a stream caught midway, the boot
   * screen) and are reported but not counted.
   */
  | {
      readonly snap: string
      readonly until?: Pattern
      readonly settle?: number
      readonly racy?: boolean
      readonly note?: string
    }

export interface Scenario {
  readonly name: string
  readonly about: string
  readonly size: readonly [number, number]
  /** Steps of `tests/e2e/fake_provider.py`'s script, one per main-agent model request. */
  readonly model: readonly unknown[]
  /** YAML appended to the home's config.yaml. */
  readonly config?: string
  readonly args?: readonly string[]
  readonly steps: readonly Step[]
}

/**
 * What differs between two runs of the same program and is not the interface: clocks, elapsed
 * times, ids, the version stamp, spinner frames. Applied to every row before comparing.
 */
const RULES: ReadonlyArray<readonly [RegExp, string]> = [
  [/\b\d{8}_\d{6}_[0-9a-f]{6,}\b/g, '<session-id>'],
  // The same id cut to a column (the session switcher): its date part changes every day. Main's
  // gateway names its sessions `local-<hex>`, random per run, cut the same way.
  [/\b\d{8}_\d{0,6}…/g, '<sid>…'],
  [/\blocal-[0-9a-f]{0,8}…/g, '<sid>…'],
  // The composer's empty-state example is picked at random.
  [/Try "[^"]*"( for commands)?|Try <placeholder>|Ask me anything…/g, '<placeholder>'],
  [/(Session:? +)[0-9a-f]{6,12}\b/g, '$1<id>'],
  // The version and its release date; the header is centred, so its padding moves with them.
  // A skin names the agent itself (`Poseidon Agent`).
  [/ +(\S+ )?Agent (v\S+( \(\d{4}\.\d+\.\d+\))?|<version>) +/g, ' $1Agent <version> '],
  // The busy indicator is a random face and a random verb.
  [/─ \S.*? [a-z]+…(?= +·)/g, '─ <busy>…'],
  [/\b\d{1,2}:\d{2}(:\d{2})?( ?[AP]M)?\b/g, '<time>'],
  [/\b(\d+h ?)?(\d+m ?)?\d+(\.\d+)?(ms|s)\b/g, '<dur>'],
  [/\b\d+m\b(?= |$)/g, '<dur>'],
  // A running tool's spinner: one braille frame between the bullet and the label.
  [/● [\u2800-\u28ff] (?=\S)/g, '● <spin> '],
  // Main counts reasoning tokens from what had arrived when it drew the row.
  [/~(\d+|<n>) tokens {2,}/g, '~<n> tokens  '],
  [/~\d+ tokens/g, '~<n> tokens'],
  // The system prompt carries today's date (its weekday's length moves the count); its exact bytes
  // are judged by scripts/contracts/capture.py (turns), not here.
  [/(System Prompt — )[\d,]+( chars)/g, '$1<n>$2'],
  // Tokens per second is a measurement of the run, like a duration.
  [/↑ \d+ t\/s/g, '↑ <n> t/s'],
]

export function normalize(row: string): string {
  let out = row
  for (const [pattern, replacement] of RULES) out = out.replace(pattern, replacement)
  // The busy face has no fixed width, so the status rule's padding moves with it.
  if (out.includes('<busy>')) out = out.replace(/ {2,}/g, ' ')
  // So does the rate's digit count, before the right-hand label's fixed column.
  // A clock's digit count (`9s`, `12s`) moves it the same way: how long a run took is not the UI.
  if (out.includes('<n> t/s') || out.includes('<dur>')) out = out.replace(/ {2,}(?=─ )/g, ' ')
  return out
}

export function matches(screen: readonly string[], pattern: Pattern): boolean {
  const text = screen.join('\n')
  return typeof pattern === 'string' ? text.includes(pattern) : pattern.test(text)
}

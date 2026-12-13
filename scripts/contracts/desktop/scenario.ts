// Scenario: what a user has, how the app is set up, and what happens, in renderer-neutral terms.
//
// A scenario is domain data, not any backend's wire. The same JSON file drives main's renderer (the
// `main` target translates it into main's preload bridge, REST and JSON-RPC answers, see
// ./main/backend.ts) and the new renderer (the `new` target hands it over as is, see ./new/target.ts).
// Scenario files live in contracts/desktop/scenarios/<name>.json.
//
// Conventions shared by every field:
// - Times are ISO 8601 strings in UTC. The page clock starts at CLOCK_START and only moves through
//   `advance` steps (and the fixed settle steps the runner takes after each action, see runner.ts).
// - Ids are opaque strings chosen by the scenario author; the targets must show them as given.
// - Every list the captured screens show comes from the seed. A list the seed omits is empty.

export const CLOCK_START = '2026-12-01T12:00:00Z'

export interface Scenario {
  /** File name without `.json`; also the golden folder name. */
  name: string
  description: string
  seed: Seed
  settings: Settings
  steps: Step[]
}

/**
 * A scenario as stored on disk. `seed` may name a shared seed in contracts/desktop/seeds/<name>.json
 * instead of holding one, and `seedPatch` then overrides top-level seed fields. Targets always receive
 * the resolved `Scenario`.
 */
export interface ScenarioFile extends Omit<Scenario, 'seed'> {
  seed: Seed | string
  seedPatch?: Partial<Seed>
}

// ---------------------------------------------------------------------------------------------
// Settings: how the app is set up before the first page load.

export interface Settings {
  /** `portal` is the default (redesign) shell; `classic` is the older one. */
  shell: 'classic' | 'portal'
  /** UI language, a bundled locale code: en zh zh-hant ja ar ru fr de es. */
  locale: string
  theme: 'dark' | 'light'
  /**
   * Which window kind the page is. `main` is the app window; the others are the auxiliary windows
   * main's renderer serves from the same bundle (`?win=`). Default `main`.
   */
  window?: WindowKind
  /** First-run state: true shows onboarding (the first-task setup) when the app supports it. */
  firstRun?: boolean
  /**
   * The first page's size in CSS pixels; default 1280x800. A window kind's real size is in
   * WINDOW_FRAMES; a scenario about a window at its real size copies it from there.
   */
  viewport?: Viewport
  /**
   * The window has no backdrop of its own (Electron `transparent: true`): the page is shot without
   * the browser's default white, so what the renderer leaves unpainted is transparent in the PNG.
   */
  transparent?: boolean
}

export type WindowKind = 'main' | 'quick' | 'secondary' | 'wake' | 'hud' | 'browser' | 'overlay'

export interface Viewport {
  width: number
  height: number
}

/**
 * Each window kind as main's Electron process opens it: its first size and whether the window is
 * transparent. Read from main's main process (`apps/desktop/electron/`); the rewrite's own table is
 * `apps/desktop/main/geometry.ts` and `main/windows/kinds.ts`.
 *
 * - main: `window-state.ts` WINDOW_SIZES.normal, 88 % of the work area clamped to 1280x820..1760x1100;
 *   opaque (macOS vibrancy and Windows backdrop material are native, see README).
 * - secondary (session pop-out): `session-windows.ts` SESSION_WINDOW_MIN_WIDTH/HEIGHT, opened at its
 *   minimum 420x620 (main.ts `spawnSecondaryWindow`); opaque.
 * - browser (browser pop-out): `browser-windows.ts` BROWSER_WINDOW_WIDTH/HEIGHT 960x720; opaque.
 * - hud: `hud-geometry.ts` HUD_WIDTH/HEIGHT 620x320 (`defaultHudBounds`); frameless, transparent.
 * - quick (Quick Entry): `quick-entry.ts` QUICK_ENTRY_WINDOW_WIDTH/HEIGHT 640x168; frameless, transparent.
 * - wake (wake cue): `wake-indicator.ts` WAKE_INDICATOR_WINDOW_WIDTH/HEIGHT 176x52; frameless, transparent.
 * - overlay (pet): main.ts `spawnPetOverlayWindow`, the renderer's bounds or 220x220; frameless, transparent.
 */
export const WINDOW_FRAMES: Readonly<Record<WindowKind, Viewport & { transparent: boolean }>> = {
  browser: { height: 720, transparent: false, width: 960 },
  hud: { height: 320, transparent: true, width: 620 },
  main: { height: 820, transparent: false, width: 1280 },
  overlay: { height: 220, transparent: true, width: 220 },
  quick: { height: 168, transparent: true, width: 640 },
  secondary: { height: 620, transparent: false, width: 420 },
  wake: { height: 52, transparent: true, width: 176 }
}

// ---------------------------------------------------------------------------------------------
// Seed: the user's data, as the backend would hold it.

export interface Seed {
  /** Agent profiles. The first one is the default profile and the one the app opens on. */
  profiles: Profile[]
  /** Model providers the user has configured, with their models. */
  providers: Provider[]
  /** The model new chats use. */
  currentModel: { provider: string; model: string }
  /** Reasoning effort for new chats: none minimal low medium high xhigh. */
  reasoningEffort?: string
  /** Stored conversations, newest activity first or in any order (targets sort by `updatedAt`). */
  sessions: Session[]
  /**
   * Agent config values by dotted key (`display.show_reasoning`, `approvals.mode`, ...). Keys not
   * given take the product default.
   */
  config: Record<string, unknown>
  /** The working directory new chats start in. */
  cwd: string
  /** Installed skills. */
  skills?: Skill[]
  /** Scheduled jobs (classic: Cron, portal: Routines). */
  cronJobs?: CronJob[]
  /** Configured MCP servers. */
  mcpServers?: McpServer[]
  /** Files on the machine the agent runs on, by absolute path: a `data:` URL for binary files
   *  (images), plain text otherwise. */
  files?: Record<string, string>
  /** Next ids the backend hands out, in order, when the app creates a session. */
  newSessionIds?: string[]
}

export interface Profile {
  name: string
  displayName?: string
  description?: string
}

export interface Provider {
  /** Stable slug (`anthropic`, `openrouter`, ...). */
  id: string
  name: string
  models: string[]
}

export interface Session {
  id: string
  title: string
  /** Owning profile; default: the first profile. */
  profile?: string
  createdAt: string
  updatedAt: string
  model?: string
  pinned?: boolean
  archived?: boolean
  cwd?: string
  messages: Message[]
}

export interface Message {
  role: 'assistant' | 'user'
  at: string
  parts: Part[]
}

/** One piece of a message, in display order. */
export type Part =
  | { kind: 'text'; text: string }
  | { kind: 'reasoning'; text: string }
  | {
      kind: 'tool'
      id: string
      name: string
      args: Record<string, unknown>
      /** Absent while the call has no result. */
      result?: string
      status?: 'error' | 'ok'
    }
  /** An image file; its bytes are `seed.files[path]`. */
  | { kind: 'image'; path: string; alt?: string }

export interface Skill {
  name: string
  description: string
  category?: string
  enabled?: boolean
}

export interface CronJob {
  id: string
  name: string
  prompt: string
  /** Cron expression or `every 1h` style schedule. */
  schedule: string
  enabled: boolean
  nextRunAt?: string
  lastRunAt?: string
}

export interface McpServer {
  name: string
  transport: 'http' | 'stdio'
  command?: string
  url?: string
  enabled: boolean
  tools?: number
}

// ---------------------------------------------------------------------------------------------
// Steps: user actions, backend pushes, clock moves and captures, run in order.

export type Step =
  | { do: 'navigate'; path: string }
  | { do: 'reload' }
  | { do: 'click'; target: Target }
  | { do: 'hover'; target: Target }
  | { do: 'type'; target?: Target; text: string }
  | { do: 'press'; key: string; target?: Target }
  | { do: 'push'; event: Push }
  | { do: 'advance'; ms: number }
  /**
   * Turn the mouse wheel over the scrolling pane that holds `target` (the transcript, say), at the
   * middle of its visible part: `deltaY` CSS pixels, negative scrolls up. The target need not be
   * on screen. A user's scroll, so the app sees wheel events, not a programmatic scroll.
   */
  | { do: 'scroll'; target: Target; deltaY: number }
  /**
   * Wait, without moving the page clock, until what loads after the page settled has drawn (see
   * Rendered). Waits up to 10 s of real time; a run whose wait ran out logs `wait timed out` and
   * goes on, and `capture` refuses to write golden files from such a run.
   */
  | { do: 'wait'; until: Rendered; count: number }
  | { do: 'capture'; name: string; description: string }
  /**
   * Open another window of the app as a second page in the same browser context (same origin and
   * storage, as Electron's windows share one session) against the same backend, and act on it from
   * here on. `page` names it for `focus`. Without `path`, the page opens at the route of the oldest
   * window request of this kind the app made (main's renderer asking its process for a session
   * pop-out, say); the run fails if there is none.
   */
  | { do: 'open'; page: string; window: WindowKind; path?: string; viewport?: Viewport; transparent?: boolean }
  /** Act on (and capture) another open page. The first page is named after its window kind. */
  | { do: 'focus'; page: string }

/**
 * Output of a library both apps load on first use, counted by the library's own markup (not an
 * app's): the wait holds until the page shows at least `count` of them.
 * - `math`: formulas KaTeX has typeset (`.katex` roots; a display formula is one).
 * - `highlight`: code blocks and diffs shiki has tokenized (innermost `pre` elements whose code
 *   holds shiki's token spans, which carry their colour inline). A fence in a language shiki does
 *   not know stays plain and is not counted.
 */
export type Rendered = 'highlight' | 'math'

/**
 * An element located the way a user finds it: by ARIA role and accessible name, or by visible text.
 * `nth` picks among several matches (0-based, default 0). Never CSS classes or test ids.
 */
export type Target =
  | { role: string; name?: string; exact?: boolean; nth?: number; within?: Target }
  | { text: string; exact?: boolean; nth?: number; within?: Target }

/**
 * A backend event in neutral vocabulary. `session` defaults to the session the user last sent a
 * prompt in (or the open one). `turn` names a turn; any string the scenario picks.
 */
export type Push =
  | { type: 'turn.started'; session?: string; turn: string }
  /** Assistant reply text. `segment` counts reply segments within the turn (0, then 1 after a tool
   *  call, ...); `offset` is the character offset of `text` within its segment. */
  | { type: 'text.delta'; session?: string; turn: string; segment: number; offset: number; text: string }
  | { type: 'reasoning.delta'; session?: string; turn: string; text: string }
  | { type: 'tool.started'; session?: string; turn: string; id: string; name: string; args: Record<string, unknown> }
  | { type: 'tool.progress'; session?: string; turn: string; id: string; name: string; message: string }
  | {
      type: 'tool.completed'
      session?: string
      turn: string
      id: string
      name: string
      result: string
      status?: 'error' | 'ok'
      durationMs?: number
      /** A file edit's unified diff, as the agent reports it beside the result. */
      diff?: string
    }
  | {
      type: 'approval.requested'
      session?: string
      turn: string
      id: string
      command: string
      description: string
    }
  | { type: 'approval.resolved'; session?: string; id: string; decision: 'approved' | 'denied' }
  | { type: 'clarify.requested'; session?: string; turn: string; id: string; question: string; choices: string[] }
  /** The turn ended; `text` is the full final reply (all segments joined). */
  | { type: 'turn.completed'; session?: string; turn: string; text: string }
  /** The turn stopped because the user pressed Stop; `text` is the reply as far as it got. */
  | { type: 'turn.interrupted'; session?: string; turn: string; text: string }
  | { type: 'session.title'; session?: string; title: string }
  /** The stored session list changed (the seed's `sessions` is re-read). */
  | { type: 'sessions.changed' }

/** One captured screen, as listed in contracts/desktop/index.json. */
export interface CaptureEntry {
  scenario: string
  capture: string
  route: string
  shell: Settings['shell']
  locale: string
  theme: Settings['theme']
  window: WindowKind
  /** The page the capture was taken on, when the scenario opened more than one. */
  page?: string
  viewport: { width: number; height: number; deviceScaleFactor: number }
  /** The page was shot without a backdrop (Settings.transparent). */
  transparent?: boolean
  noisy: boolean
  noise?: string
  description: string
}

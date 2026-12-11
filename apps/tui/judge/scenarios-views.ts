/**
 * Scenarios for the views run 2 added: a skin chosen in config, the skills hub's inspect view, the
 * model picker's later steps, and the session switcher with a stored session.
 */

import type { Scenario } from './scenario'

const READY = '· /help for commands'
const IDLE = /─ ready │/

export const VIEW_SCENARIOS: readonly Scenario[] = [
  {
    name: 'skin-start',
    about:
      'display.skin: poseidon in config: the banner, hero, colours, prompt glyph and tool prefix at start; /skin names it',
    // Wide enough for poseidon's 113-cell logo (main draws the logo when cols - 2 >= width + 2).
    size: [120, 34],
    config: 'display:\n  skin: poseidon\n',
    model: [
      { tool_calls: [{ name: 'terminal', arguments: { command: 'echo hello-from-tool' } }] },
      { text: 'The tool printed **hello-from-tool**.' },
    ],
    steps: [
      { wait: READY },
      { snap: 'ready', settle: 1200 },
      { keys: '/skin<enter>' },
      { snap: 'current', until: 'skin: poseidon' },
      { keys: 'Run echo for me<enter>' },
      { wait: 'The tool printed' },
      { snap: 'answered', until: 'Fake title' },
    ],
  },
  {
    name: 'skills-inspect',
    about: '/skills, Enter on the first category, Enter on its first skill: the inspect view; Esc goes back',
    size: [100, 30],
    model: [],
    steps: [
      { wait: READY },
      { keys: '/skills<enter>' },
      { wait: 'Skills Hub' },
      { keys: '<enter>' },
      { wait: 'skill(s)' },
      { keys: '<enter>' },
      // Main's inspect asks the remote skills hub; offline it answers nothing after about 5 s, and
      // the view settles without the "loading…" row.
      { wait: 'i reinspect' },
      { pause: 8000 },
      { snap: 'inspect', until: 'i reinspect', settle: 1000 },
      { keys: '<esc>' },
      { snap: 'back', until: 'skill(s)' },
    ],
  },
  {
    name: 'model-steps',
    about:
      '/model: ^g toggles the persist scope, Enter on the current provider shows step 2, Enter on its model step 3, Esc back',
    size: [100, 30],
    model: [],
    steps: [
      { wait: READY },
      { keys: '/model<enter>' },
      { wait: 'Select provider' },
      // Ctrl+G: there is no named key for it, so the byte itself.
      { keys: '\u0007' },
      { snap: 'global', until: 'persist: global' },
      { keys: '<enter>' },
      { snap: 'step2', until: 'Select model' },
      { keys: '<enter>' },
      { snap: 'step3', until: 'Reasoning effort' },
      { keys: '<esc>' },
      { snap: 'back', until: 'Select model' },
      { keys: 'q' },
      { wait: IDLE },
    ],
  },
  {
    name: 'sessions-stored',
    about:
      'one turn, relaunch, Ctrl+X: the switcher; Ctrl+D on the earlier session leaves it resumable (main: its daemon still held it live); d d deletes it',
    size: [100, 30],
    model: [{ text: 'First answer.' }],
    steps: [
      { wait: READY },
      { keys: 'hello<enter>' },
      { wait: 'First answer.' },
      { wait: IDLE },
      { relaunch: [] },
      { wait: READY },
      { keys: '<c-x>' },
      { snap: 'switcher', until: 'Sessions', settle: 1500 },
      { keys: '<down>' },
      // Main's gateway daemon outlives the first launch, so the earlier session is still live
      // there; Ctrl+D closes it and it moves to the resumable list. Without a daemon the earlier
      // session is resumable from the start and Ctrl+D on a stored row does nothing.
      { keys: '<c-d>' },
      { snap: 'stored-row', settle: 2500 },
    ],
  },
  {
    name: 'sessions-delete',
    about:
      'one turn, /new (main asks first), Ctrl+X: the ended session is resumable, in the history columns (age, message count); d arms the delete, d deletes',
    size: [100, 30],
    model: [{ text: 'First answer.' }],
    steps: [
      { wait: READY },
      { keys: 'hello<enter>' },
      { wait: 'First answer.' },
      { wait: IDLE },
      { keys: '/new<enter>' },
      { snap: 'confirm-new', until: 'Start a new session?' },
      { keys: 'y' },
      { wait: 'new session started' },
      { wait: IDLE },
      { keys: '<c-x>' },
      { snap: 'switcher', until: '1 resumable', settle: 1500 },
      { keys: '<down>' },
      { snap: 'history-row', until: 'd delete' },
      { keys: 'd' },
      { snap: 'confirm', until: 'press d again' },
      { keys: 'd' },
      { snap: 'deleted', until: '0 resumable', settle: 1500 },
      { keys: '<esc>' },
      { snap: 'closed', until: IDLE },
    ],
  },
]

/**
 * Scenarios for the composer and busy input (`INVENTORY.md` §4.3, 4.6-4.8, 5.1-5.2): the queued
 * messages strip, busy modes, `!cmd` and `{!cmd}`, Esc Esc, undo. A first reply held back by the
 * fake model's `delay` keeps a turn busy without changing the screen while keys are typed.
 */

import type { Scenario } from './scenario'

const READY = '· /help for commands'
const IDLE = /─ ready │/
/** The composer's placeholder while a turn runs. */
const BUSY = 'Ctrl+C to interrupt'

/** Ctrl+Z, Ctrl+Y: written as the bytes a terminal sends (the key table has no name for them). */
const CTRL_Z = '\x1a'
const CTRL_Y = '\x19'

export const INPUT_SCENARIOS: readonly Scenario[] = [
  {
    name: 'queue',
    about:
      'two messages typed while a held reply runs fill the queued strip; Up edits, Esc cancels; the queue drains',
    size: [100, 30],
    config: 'display:\n  busy_input_mode: queue\n',
    model: [{ text: 'First answer.', delay: 9 }, { text: 'Second answer.' }, { text: 'Third answer.' }],
    steps: [
      { wait: READY },
      { keys: 'first<enter>' },
      { wait: BUSY },
      // main fills the status rule in (voice, session count, the prompt as title) a moment later
      { pause: 2000 },
      { keys: 'second<enter>' },
      { keys: 'third<enter>' },
      { snap: 'queued', until: 'queued (2)' },
      { keys: '<up>' },
      { snap: 'editing', until: 'editing 1' },
      { keys: '<esc>' },
      { snap: 'edit-cancelled' },
      { snap: 'drained', until: 'Third answer.', settle: 2500 },
    ],
  },
  {
    name: 'queue-delete',
    about: 'three queued messages; the second is selected (Up, Up) and Ctrl+X deletes it',
    size: [100, 30],
    config: 'display:\n  busy_input_mode: queue\n',
    model: [{ text: 'First answer.', delay: 9 }, { text: 'Next answer.' }, { text: 'Last answer.' }],
    steps: [
      { wait: READY },
      { keys: 'first<enter>' },
      { wait: BUSY },
      // main fills the status rule in (voice, session count, the prompt as title) a moment later
      { pause: 2000 },
      { keys: 'one<enter>two<enter>three<enter>' },
      { wait: 'queued (3)' },
      { keys: '<up><up>' },
      { snap: 'selected', until: 'editing 2' },
      { keys: '<c-x>' },
      { snap: 'deleted', until: 'queued (2)' },
      { snap: 'drained', until: 'Last answer.', settle: 2500 },
    ],
  },
  {
    name: 'queue-edit',
    about: 'two queued messages; the first is selected, changed and sent back with Enter',
    size: [100, 30],
    config: 'display:\n  busy_input_mode: queue\n',
    model: [{ text: 'First answer.', delay: 9 }, { text: 'Next answer.' }, { text: 'Last answer.' }],
    steps: [
      { wait: READY },
      { keys: 'first<enter>' },
      { wait: BUSY },
      // main fills the status rule in (voice, session count, the prompt as title) a moment later
      { pause: 2000 },
      { keys: 'one<enter>two<enter>' },
      { wait: 'queued (2)' },
      { keys: '<up>' },
      { wait: 'editing 1' },
      { keys: ' edited' },
      { snap: 'changed', until: 'edited' },
      { keys: '<enter>' },
      { snap: 'resent', settle: 1200 },
      { snap: 'drained', until: 'Last answer.', settle: 2500 },
    ],
  },
  {
    name: 'busy-interrupt',
    about: 'busy_input_mode interrupt: a message typed while a reply streams stops it and runs next',
    size: [100, 30],
    config: 'display:\n  busy_input_mode: interrupt\n',
    model: [
      { text: 'A slow answer that streams one word at a time for a while.', chunk_delay: 0.6 },
      { text: 'Answer to the second.' },
    ],
    steps: [
      { wait: READY },
      { keys: 'first<enter>' },
      { wait: 'A slow' },
      { keys: 'second<enter>' },
      { snap: 'after', until: 'Answer to the second.', settle: 2500 },
    ],
  },
  {
    name: 'busy-default',
    about: 'no busy_input_mode in config: a message typed while a reply streams',
    size: [100, 30],
    model: [
      { text: 'A slow answer that streams one word at a time for a while.', chunk_delay: 0.6 },
      { text: 'Answer to the second.' },
    ],
    steps: [
      { wait: READY },
      { keys: 'first<enter>' },
      { wait: 'A slow' },
      { keys: 'second<enter>' },
      { snap: 'after', until: 'Answer to the second.', settle: 2500 },
    ],
  },
  {
    name: 'busy-command',
    about: '/busy shows the mode; /busy steer sets it',
    size: [100, 30],
    model: [],
    steps: [
      { wait: READY },
      { keys: '/busy<enter>' },
      { snap: 'status', until: 'busy input mode' },
      { keys: '/busy steer<enter>' },
      { snap: 'set', until: 'busy input mode: steer' },
    ],
  },
  {
    name: 'shell',
    about: '`!cmd` runs a shell command; `{!cmd}` splices its output into the message sent',
    size: [100, 30],
    model: [{ text: 'You said six.' }],
    steps: [
      { wait: READY },
      { keys: '!echo $((6*7))' },
      { snap: 'typed' },
      { keys: '<enter>' },
      { snap: 'ran', until: /\b42\b/ },
      { keys: 'the number is {!echo six}<enter>' },
      { snap: 'spliced', until: 'You said six.', settle: 2500 },
    ],
  },
  {
    name: 'esc-esc',
    about: 'Esc Esc discards a draft into history, Up recalls it; on an idle empty composer one Esc primes',
    size: [100, 30],
    model: [{ text: 'First answer.' }],
    steps: [
      { wait: READY },
      { keys: 'hello<enter>' },
      { wait: 'First answer.' },
      { wait: IDLE },
      { keys: 'a draft to throw away' },
      { keys: '<esc><esc>' },
      { snap: 'discarded', settle: 1200 },
      { keys: '<up>' },
      { snap: 'recalled' },
      { keys: '<c-c>' },
      { keys: '<esc>' },
      { snap: 'primed', until: 'esc again' },
    ],
  },
  {
    name: 'undo',
    about: 'Ctrl+W deletes a word, Ctrl+Z puts it back, Ctrl+Y takes it out again, two more Ctrl+Z',
    size: [100, 30],
    model: [],
    steps: [
      { wait: READY },
      { keys: 'hello brave new world' },
      { keys: '<c-w>' },
      { snap: 'cut' },
      { keys: CTRL_Z },
      { snap: 'undone' },
      { keys: CTRL_Y },
      { snap: 'redone' },
      { keys: `${CTRL_Z}${CTRL_Z}${CTRL_Z}` },
      { snap: 'undone-three' },
    ],
  },
]

/** The scripted flows the judge runs. See `scenario.ts` for the step language. */

import type { Scenario } from './scenario'
import { VIEW_SCENARIOS } from './scenarios-views'
import { INPUT_SCENARIOS } from './scenarios-input'

/** The intro panel's last line: the backend answered and the tool and skill counts are in. */
const READY = '· /help for commands'
const IDLE = /─ ready │/

const TOOL_TURN = [
  { tool_calls: [{ name: 'terminal', arguments: { command: 'echo hello-from-tool' } }] },
  { text: 'The tool printed **hello-from-tool**.' },
]

const MARKDOWN = [
  '# Heading one',
  '',
  'Some **bold**, some *italic*, some `inline code` and a [link](https://example.com).',
  '',
  '## A list',
  '',
  '- first item',
  '- second item with `code`',
  '  - nested item',
  '1. numbered one',
  '2. numbered two',
  '',
  '> a quoted line',
  '',
  '```python',
  'def greet(name):',
  '    return f"hello {name}"  # `not markdown`',
  '```',
  '',
  '| Name | Value |',
  '|------|-------|',
  '| a    | 1     |',
  '| bb   | 22    |',
  '',
  'Done.',
].join('\n')

const LONG = [
  'The first paragraph is long enough to wrap at every width the judge uses, so that resizing the',
  'terminal has to reflow it without losing or repeating a single character of what was written.',
  '',
  'A second paragraph follows, with a list:',
  '',
  '- alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma',
  '- the end',
].join('\n')

export const SCENARIOS: readonly Scenario[] = [
  {
    name: 'start',
    about: 'launch, the screen while the backend starts, then the ready screen',
    size: [100, 30],
    model: [],
    steps: [
      {
        snap: 'booting',
        until: 'Hermes Agent',
        settle: 0,
        racy: true,
        note: 'first paint, before the backend answers',
      },
      { snap: 'ready', until: READY },
    ],
  },
  {
    name: 'start-small',
    about: 'the ready screen in an 80x24 terminal',
    size: [80, 24],
    model: [],
    steps: [{ snap: 'ready', until: READY }],
  },
  {
    name: 'tool-turn',
    about: 'send a message; the reply runs a terminal tool call, then answers',
    size: [100, 30],
    model: TOOL_TURN,
    steps: [
      { wait: READY },
      { keys: 'Run echo for me' },
      { snap: 'typed' },
      { keys: '<enter>' },
      { wait: 'The tool printed' },
      // Main shows the title from its 1.5 s roster poll once the title model has answered: the
      // titled rule is what a user sees a moment after the reply, so both sides wait for it.
      { snap: 'answered', until: 'Fake title' },
    ],
  },
  {
    name: 'markdown',
    about: 'a reply with headings, emphasis, code spans, lists, a quote, a fenced block and a table',
    size: [100, 40],
    model: [{ text: MARKDOWN }],
    steps: [{ wait: READY }, { keys: 'show markdown<enter>' }, { snap: 'answered', until: 'Done.' }],
  },
  {
    name: 'reasoning',
    about: 'a reply with reasoning, with display.show_reasoning on',
    size: [100, 30],
    config: 'display:\n  show_reasoning: true\n',
    model: [{ reasoning: 'The user wants a short answer. I will keep it brief.', text: 'Brief answer.' }],
    steps: [{ wait: READY }, { keys: 'think first<enter>' }, { snap: 'answered', until: 'Brief answer.' }],
  },
  {
    name: 'approval',
    about: 'a dangerous command asks for approval; Enter allows it once',
    size: [100, 30],
    model: [
      { tool_calls: [{ name: 'terminal', arguments: { command: 'rm -rf /tmp/hermes-judge-nothing-here' } }] },
      { text: 'Removed.' },
    ],
    steps: [
      { wait: READY },
      { keys: 'delete it<enter>' },
      { snap: 'asked', until: 'approval required' },
      { keys: '<enter>' },
      { snap: 'allowed', until: 'Removed.' },
    ],
  },
  {
    name: 'approval-deny',
    about: 'a dangerous command asks for approval; 4 denies it',
    size: [100, 30],
    model: [
      { tool_calls: [{ name: 'terminal', arguments: { command: 'rm -rf /tmp/hermes-judge-nothing-here' } }] },
      { text: 'Understood, I did not run it.' },
    ],
    steps: [
      { wait: READY },
      { keys: 'delete it<enter>' },
      { wait: 'approval required' },
      { keys: '4' },
      { snap: 'denied', until: 'did not run it' },
    ],
  },
  {
    name: 'clarify',
    about: 'the agent asks a question with choices; Down then Enter picks the second',
    size: [100, 30],
    model: [
      {
        tool_calls: [
          {
            name: 'clarify',
            arguments: { questions: [{ question: 'Which colour?', choices: ['red', 'blue'] }] },
          },
        ],
      },
      { text: 'Blue it is.' },
    ],
    steps: [
      { wait: READY },
      { keys: 'ask me<enter>' },
      { snap: 'asked', until: 'Which colour?' },
      { keys: '<down>' },
      { snap: 'moved' },
      { keys: '<enter>' },
      { snap: 'answered', until: 'Blue it is.' },
    ],
  },
  {
    name: 'clarify-free',
    about: 'two questions; the first answered by choice, the second by typed text',
    size: [100, 30],
    model: [
      {
        tool_calls: [
          {
            name: 'clarify',
            arguments: {
              questions: [{ question: 'Which colour?', choices: ['red', 'blue'] }, { question: 'Why?' }],
            },
          },
        ],
      },
      { text: 'Noted.' },
    ],
    steps: [
      { wait: READY },
      { keys: 'ask me twice<enter>' },
      { snap: 'asked', until: 'Which colour?' },
      { keys: '<enter>' },
      { snap: 'second', until: 'Why?' },
      { keys: 'because it is warm' },
      { snap: 'typed' },
      { keys: '<enter>' },
      {
        snap: 'answered',
        until: 'Noted.',
        settle: 2000,
        racy: true,
        note: 'main adds the answers as a user row, sometimes after the reply and sometimes not within 2 s',
      },
    ],
  },
  {
    name: 'interrupt',
    about: 'Ctrl+C while a reply streams (one chunk a second) stops it',
    size: [100, 30],
    model: [{ text: 'A long answer that streams slowly and is interrupted early.', chunk_delay: 1.0 }],
    steps: [
      { wait: READY },
      { keys: 'long one<enter>' },
      { snap: 'streaming', until: 'A long', settle: 0, racy: true },
      { keys: '<c-c>' },
      { snap: 'interrupted', until: IDLE },
      { keys: 'again<enter>' },
      { snap: 'next-turn', until: 'done' },
    ],
  },
  {
    name: 'resize',
    about: 'shrink the terminal while a reply streams, then grow it after it is done',
    size: [100, 30],
    model: [{ text: LONG, chunk_delay: 0.05 }],
    steps: [
      { wait: READY },
      { keys: 'write a lot<enter>' },
      { wait: 'The first' },
      { resize: [72, 24] },
      {
        snap: 'narrow',
        until: 'the end',
        settle: 2500,
        note: 'the auto title lands a moment after the reply',
      },
      { resize: [120, 36] },
      { snap: 'wide' },
    ],
  },
  {
    name: 'error',
    about: 'the provider refuses the request (HTTP 400)',
    size: [100, 30],
    model: [{ status: 400, error: 'bad request from fake provider' }],
    steps: [{ wait: READY }, { keys: 'fail now<enter>' }, { snap: 'shown', until: 'Provider said' }],
  },
  {
    name: 'slash',
    about: 'the slash palette: open, filter, complete with Tab, clear',
    size: [100, 30],
    model: [],
    steps: [
      { wait: READY },
      { keys: '/' },
      { snap: 'open' },
      { keys: 'mo' },
      { snap: 'filtered' },
      { keys: '<tab>' },
      { snap: 'completed' },
      { keys: '<c-u>' },
      { snap: 'cleared' },
    ],
  },
  {
    name: 'help',
    about: '/help',
    size: [100, 30],
    model: [],
    steps: [{ wait: READY }, { keys: '/help<enter>' }, { snap: 'shown', until: IDLE }],
  },
  {
    name: 'pickers',
    about:
      'after one turn: the model picker and the skills hub (q closes them), the session picker (Esc closes it)',
    size: [100, 30],
    model: [{ text: 'First answer.' }],
    steps: [
      { wait: READY },
      { keys: 'hello<enter>' },
      { wait: 'First answer.' },
      { wait: IDLE },
      { keys: '/model<enter>' },
      { snap: 'model', until: 'Select provider' },
      { keys: 'q' },
      { snap: 'model-closed', until: IDLE },
      { keys: '/skills<enter>' },
      { snap: 'skills', until: 'Skills Hub' },
      { keys: '<enter>' },
      { snap: 'skills-category' },
      { keys: 'q' },
      { wait: IDLE },
      { keys: '/resume<enter>' },
      { snap: 'sessions', settle: 1200 },
      { keys: '<esc>' },
      { snap: 'sessions-closed', until: IDLE },
    ],
  },
  {
    name: 'theme',
    about: '/theme shows the mode, /theme light switches it, /skin ares switches the skin',
    size: [100, 30],
    model: [],
    steps: [
      { wait: READY },
      { keys: '/theme<enter>' },
      { snap: 'current', until: 'theme: auto' },
      { keys: '/theme light<enter>' },
      { snap: 'light', settle: 1200 },
      { keys: '/skin ares<enter>' },
      { snap: 'ares', settle: 1500 },
    ],
  },
  {
    name: 'composer',
    about: 'multiline input, a large paste collapsed to a chip, send, then Up recalls history',
    size: [100, 30],
    model: [{ text: 'Got both lines.' }, { text: 'Got the paste.' }],
    steps: [
      { wait: READY },
      { keys: 'line one<a-enter>line two' },
      { snap: 'multiline' },
      { keys: '<enter>' },
      { wait: 'Got both lines.' },
      { snap: 'sent', until: 'Fake title' },
      { paste: Array.from({ length: 12 }, (_, i) => `pasted line ${i + 1} with some text`).join('\n') },
      { snap: 'pasted' },
      { keys: '<enter>' },
      { snap: 'paste-sent', until: 'Got the paste.' },
      { keys: '<up>' },
      { snap: 'history' },
    ],
  },
  {
    name: 'resume',
    about: 'one turn, quit, launch again with --continue: the conversation is back',
    size: [100, 30],
    model: [{ text: 'Remember the word: tangerine.' }, { text: 'The word was tangerine.' }],
    steps: [
      { wait: READY },
      { keys: 'remember a word<enter>' },
      { wait: 'tangerine' },
      { wait: IDLE },
      { relaunch: ['--continue'] },
      { snap: 'resumed', until: 'tangerine', settle: 1500 },
      { keys: 'what was it?<enter>' },
      { snap: 'continued', until: 'The word was' },
    ],
  },
  ...INPUT_SCENARIOS,
  ...VIEW_SCENARIOS,
]

# Terminal UI golden screens (captured from `main`)

Written by `bun apps/tui/judge/run.ts capture`; never edit by hand. Each screen is two files:
`NN-name.txt` (text, normalized: clocks, elapsed times, ids, version, spinner frames) and
`NN-name.styled.txt` (the same rows with `{fg=..,bg=..,b,dim,i,u,inv}` tags where the style is
not the default). The steps that lead to each screen are in `apps/tui/judge/scenarios.ts`;
`scenarios.json` here is a copy of them as data. Racy screens depend on timing and are not counted.

| Scenario | Size | Screen | Waits for | Note |
|---|---|---|---|---|
| start | 100x30 | 01-booting | "Hermes Agent" | racy; first paint, before the backend answers |
| start | 100x30 | 02-ready | "· /help for commands" |  |
| start-small | 80x24 | 01-ready | "· /help for commands" |  |
| tool-turn | 100x30 | 01-typed |  |  |
| tool-turn | 100x30 | 02-answered | "Fake title" |  |
| markdown | 100x40 | 01-answered | "Done." |  |
| reasoning | 100x30 | 01-answered | "Brief answer." |  |
| approval | 100x30 | 01-asked | "approval required" |  |
| approval | 100x30 | 02-allowed | "Removed." |  |
| approval-deny | 100x30 | 01-denied | "did not run it" |  |
| clarify | 100x30 | 01-asked | "Which colour?" |  |
| clarify | 100x30 | 02-moved |  |  |
| clarify | 100x30 | 03-answered | "Blue it is." |  |
| clarify-free | 100x30 | 01-asked | "Which colour?" |  |
| clarify-free | 100x30 | 02-second | "Why?" |  |
| clarify-free | 100x30 | 03-typed |  |  |
| clarify-free | 100x30 | 04-answered | "Noted." | racy; main adds the answers as a user row, sometimes after the reply and sometimes not within 2 s |
| interrupt | 100x30 | 01-streaming | "A long" | racy |
| interrupt | 100x30 | 02-interrupted | /\u2500 ready \u2502/ |  |
| interrupt | 100x30 | 03-next-turn | "done" |  |
| resize | 72x24 | 01-narrow | "the end" | the auto title lands a moment after the reply |
| resize | 120x36 | 02-wide |  |  |
| error | 100x30 | 01-shown | "Provider said" |  |
| slash | 100x30 | 01-open |  |  |
| slash | 100x30 | 02-filtered |  |  |
| slash | 100x30 | 03-completed |  |  |
| slash | 100x30 | 04-cleared |  |  |
| help | 100x30 | 01-shown | /\u2500 ready \u2502/ |  |
| pickers | 100x30 | 01-model | "Select provider" |  |
| pickers | 100x30 | 02-model-closed | /\u2500 ready \u2502/ |  |
| pickers | 100x30 | 03-skills | "Skills Hub" |  |
| pickers | 100x30 | 04-skills-category |  |  |
| pickers | 100x30 | 05-sessions |  |  |
| pickers | 100x30 | 06-sessions-closed | /\u2500 ready \u2502/ |  |
| theme | 100x30 | 01-current | "theme: auto" |  |
| theme | 100x30 | 02-light |  |  |
| theme | 100x30 | 03-ares |  |  |
| composer | 100x30 | 01-multiline |  |  |
| composer | 100x30 | 02-sent | "Fake title" |  |
| composer | 100x30 | 03-pasted |  |  |
| composer | 100x30 | 04-paste-sent | "Got the paste." |  |
| composer | 100x30 | 05-history |  |  |
| resume | 100x30 | 01-resumed | "tangerine" |  |
| resume | 100x30 | 02-continued | "The word was" |  |
| queue | 100x30 | 01-queued | "queued (2)" |  |
| queue | 100x30 | 02-editing | "editing 1" |  |
| queue | 100x30 | 03-edit-cancelled |  |  |
| queue | 100x30 | 04-drained | "Third answer." |  |
| queue-delete | 100x30 | 01-selected | "editing 2" |  |
| queue-delete | 100x30 | 02-deleted | "queued (2)" |  |
| queue-delete | 100x30 | 03-drained | "Last answer." |  |
| queue-edit | 100x30 | 01-changed | "edited" |  |
| queue-edit | 100x30 | 02-resent |  |  |
| queue-edit | 100x30 | 03-drained | "Last answer." |  |
| busy-interrupt | 100x30 | 01-after | "Answer to the second." |  |
| busy-default | 100x30 | 01-after | "Answer to the second." |  |
| busy-command | 100x30 | 01-status | "busy input mode" |  |
| busy-command | 100x30 | 02-set | "busy input mode: steer" |  |
| shell | 100x30 | 01-typed |  |  |
| shell | 100x30 | 02-ran | /\b42\b/ |  |
| shell | 100x30 | 03-spliced | "You said six." |  |
| esc-esc | 100x30 | 01-discarded |  |  |
| esc-esc | 100x30 | 02-recalled |  |  |
| esc-esc | 100x30 | 03-primed | "esc again" |  |
| undo | 100x30 | 01-cut |  |  |
| undo | 100x30 | 02-undone |  |  |
| undo | 100x30 | 03-redone |  |  |
| undo | 100x30 | 04-undone-three |  |  |
| skin-start | 120x34 | 01-ready |  |  |
| skin-start | 120x34 | 02-current | "skin: poseidon" |  |
| skin-start | 120x34 | 03-answered | "Fake title" |  |
| skills-inspect | 100x30 | 01-inspect | "i reinspect" |  |
| skills-inspect | 100x30 | 02-back | "skill(s)" |  |
| model-steps | 100x30 | 01-global | "persist: global" |  |
| model-steps | 100x30 | 02-step2 | "Select model" |  |
| model-steps | 100x30 | 03-step3 | "Reasoning effort" |  |
| model-steps | 100x30 | 04-back | "Select model" |  |
| sessions-stored | 100x30 | 01-switcher | "Sessions" |  |
| sessions-stored | 100x30 | 02-stored-row |  |  |
| sessions-delete | 100x30 | 01-confirm-new | "Start a new session?" |  |
| sessions-delete | 100x30 | 02-switcher | "1 resumable" |  |
| sessions-delete | 100x30 | 03-history-row | "d delete" |  |
| sessions-delete | 100x30 | 04-confirm | "press d again" |  |
| sessions-delete | 100x30 | 05-deleted | "0 resumable" |  |
| sessions-delete | 100x30 | 06-closed | /\u2500 ready \u2502/ |  |

## Scenarios

- **start** (100x30): launch, the screen while the backend starts, then the ready screen
- **start-small** (80x24): the ready screen in an 80x24 terminal
- **tool-turn** (100x30): send a message; the reply runs a terminal tool call, then answers
- **markdown** (100x40): a reply with headings, emphasis, code spans, lists, a quote, a fenced block and a table
- **reasoning** (100x30): a reply with reasoning, with display.show_reasoning on
- **approval** (100x30): a dangerous command asks for approval; Enter allows it once
- **approval-deny** (100x30): a dangerous command asks for approval; 4 denies it
- **clarify** (100x30): the agent asks a question with choices; Down then Enter picks the second
- **clarify-free** (100x30): two questions; the first answered by choice, the second by typed text
- **interrupt** (100x30): Ctrl+C while a reply streams (one chunk a second) stops it
- **resize** (100x30): shrink the terminal while a reply streams, then grow it after it is done
- **error** (100x30): the provider refuses the request (HTTP 400)
- **slash** (100x30): the slash palette: open, filter, complete with Tab, clear
- **help** (100x30): /help
- **pickers** (100x30): after one turn: the model picker and the skills hub (q closes them), the session picker (Esc closes it)
- **theme** (100x30): /theme shows the mode, /theme light switches it, /skin ares switches the skin
- **composer** (100x30): multiline input, a large paste collapsed to a chip, send, then Up recalls history
- **resume** (100x30): one turn, quit, launch again with --continue: the conversation is back
- **queue** (100x30): two messages typed while a held reply runs fill the queued strip; Up edits, Esc cancels; the queue drains
- **queue-delete** (100x30): three queued messages; the second is selected (Up, Up) and Ctrl+X deletes it
- **queue-edit** (100x30): two queued messages; the first is selected, changed and sent back with Enter
- **busy-interrupt** (100x30): busy_input_mode interrupt: a message typed while a reply streams stops it and runs next
- **busy-default** (100x30): no busy_input_mode in config: a message typed while a reply streams
- **busy-command** (100x30): /busy shows the mode; /busy steer sets it
- **shell** (100x30): `!cmd` runs a shell command; `{!cmd}` splices its output into the message sent
- **esc-esc** (100x30): Esc Esc discards a draft into history, Up recalls it; on an idle empty composer one Esc primes
- **undo** (100x30): Ctrl+W deletes a word, Ctrl+Z puts it back, Ctrl+Y takes it out again, two more Ctrl+Z
- **skin-start** (120x34): display.skin: poseidon in config: the banner, hero, colours, prompt glyph and tool prefix at start; /skin names it
- **skills-inspect** (100x30): /skills, Enter on the first category, Enter on its first skill: the inspect view; Esc goes back
- **model-steps** (100x30): /model: ^g toggles the persist scope, Enter on the current provider shows step 2, Enter on its model step 3, Esc back
- **sessions-stored** (100x30): one turn, relaunch, Ctrl+X: the switcher; Ctrl+D on the earlier session leaves it resumable (main: its daemon still held it live); d d deletes it
- **sessions-delete** (100x30): one turn, /new (main asks first), Ctrl+X: the ended session is resumable, in the history columns (age, message count); d arms the delete, d deletes

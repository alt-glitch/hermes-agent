/** A roster click is a permanent chat. A regular conversation with the same profile stays separate. */
import { Database } from 'bun:sqlite'
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import {
  appendFileSync,
  copyFileSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  writeFileSync,
} from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { freePort } from '../../../tests/e2e/harness.ts'
import { HERMES, World, until, type AppWindow } from './world'

let world: World | null = null
/** Further machines a test starts (another saved connection's install). */
const machines: World[] = []
afterEach(() => {
  world?.close()
  world = null
  for (const other of machines.splice(0)) other.close()
})

const click = async (window: AppWindow, selector: string) => {
  await window.waitFor(`!!document.querySelector(${JSON.stringify(selector)})`, selector)
  await window.click(selector)
}

const open = async (window: AppWindow) => {
  await click(window, '.portal-agent-chat')
  return window.waitFor<string>('location.hash.startsWith("#/local-") && location.hash', 'the agent chat')
}

test(`portal: Bot Chat survives a newer side chat and restart`, async () => {
  const w = await World.create([{ text: 'Permanent answer.' }, { text: 'Separate answer.' }], {
    aux: 'Other chat',
  })
  world = w
  const first = await w.launch()
  let route = ''
  await guard(w, first, 'bots-first-portal', async () => {
    route = await open(first)
    expect(w.requests().length).toBe(0)
    await sendPrompt(first, 'A permanent question')
    await first.waitFor("document.body.innerText.includes('Permanent answer.')", 'the agent reply')
    await first.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
    await click(first, '.portal-agent-new')
    await first.waitFor('location.hash === "#/"', 'new chat')
    await sendPrompt(first, 'Another question')
    await first.waitFor("document.body.innerText.includes('Separate answer.')", 'the side reply')
    await first.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the side turn to end')
  })
  const second = await w.launch()
  await guard(w, second, 'bots-reopen-portal', async () => {
    expect(await open(second)).toBe(route)
    await second.waitFor("document.body.innerText.includes('Permanent answer.')", 'the stored reply')
    expect(await second.text('.response-text')).toContain('Permanent answer.')
    expect(w.requests().filter(request => request.body['tools'])).toHaveLength(2)
  })
}, 120_000)

const fill = async (window: AppWindow, selector: string, value: string) => {
  const field = 'document.querySelector(' + JSON.stringify(selector) + ')'
  await window.waitFor('!!' + field, selector)
  await window.eval(field + '.focus()')
  await window.eval(field + '.select()')
  await window.type(value)
}

test(`portal: create a named agent, receive only one introduction and reopen its Bot Chat`, async () => {
  const w = await World.create([{ text: 'I am a field researcher.' }, { text: 'Still here.' }], {
    aux: 'Field notes',
  })
  world = w
  const first = await w.launch()
  let route = ''
  await guard(w, first, 'create-agent-portal', async () => {
    await click(first, '[data-slot=gateway-heading] button[aria-label^="New agent"]')
    await fill(first, '.profile-form [name="name"]', 'fieldwork')
    await fill(first, '.profile-form [name="display_name"]', 'Scout')
    await fill(first, '.profile-form [name="description"]', 'Classify soil samples')
    await click(first, '.profile-form .app-dialog-button[data-variant="primary"]')
    await first.waitFor(
      "document.body.innerText.includes('I am a field researcher.') || !!document.querySelector('.app-dialog-error')",
      'agent introduction',
    )
    expect(await first.text('.app-dialog-error')).toBeNull()
    route = await first.eval<string>('location.hash')
    expect(route).toContain('profile=fieldwork')
    await first.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the introduction to finish')
    expect(w.requests().filter(request => request.body['tools'])).toHaveLength(1)
    expect(JSON.stringify(w.requests()[0]?.body)).toContain('Classify soil samples')
  })
  const second = await w.launch()
  await guard(w, second, 'reopen-agent-portal', async () => {
    await click(second, '.portal-agent-chat[aria-label="Scout"]')
    await second.waitFor(
      "document.body.innerText.includes('I am a field researcher.')",
      'the original introduction',
    )
    expect(await second.eval<string>('location.hash')).toBe(route)
    await sendPrompt(second, 'Checking in')
    await second.waitFor("document.body.innerText.includes('Still here.')", 'the second answer')
    expect(w.requests().filter(request => request.body['tools'])).toHaveLength(2)
  })
}, 120_000)

function createPeers(w: World, profiles: string[]) {
  for (const profile of profiles) {
    expect(
      spawnSync(HERMES, ['profile', 'create', profile], {
        cwd: w.dir,
        env: { ...process.env, HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home },
        timeout: 30000,
      }).status,
    ).toBe(0)
    for (const file of ['config.yaml', '.env'])
      copyFileSync(join(w.home, file), join(w.home, 'profiles', profile, file))
  }
}

test('portal: group chat routes mentions, renames, reopens and stops a second discussion', async () => {
  const w = await World.create(
    [{ text: '<b>Inert group reply</b>' }, { text: 'Delayed words '.repeat(80), chunk_delay: 0.3 }],
    { aux: 'Design' },
  )
  world = w
  createPeers(w, ['work', 'review'])
  const first = await w.launch()
  await guard(w, first, 'group-create-portal', async () => {
    await click(first, '.group-create')
    await fill(first, '.group-editor input[name=name]', 'Studio')
    await click(first, '.group-choice input[value=default]')
    await click(first, '.group-choice input[value=work]')
    await click(first, '.group-editor button[type=submit]')
    await click(first, '.group-settings')
    await fill(first, 'input[name=purpose]', 'Research weekly')
    await fill(first, 'textarea[name=notes]', 'Always compare sources')
    await first.eval(`const mode = document.querySelector('[name=routing]')
          mode.value = 'lead'
          mode.dispatchEvent(new Event('change', {bubbles: true}))`)
    await first.waitFor("!!document.querySelector('[name=lead]')", 'lead picker')
    await first.eval(`const lead = document.querySelector('[name=lead]')
          lead.value = 'default'
          lead.dispatchEvent(new Event('change', {bubbles: true}))`)
    await click(first, '.group-preferences button[type=submit]')
    await first.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('Group settings changed')",
      'published shared notes',
    )
    await fill(first, '.group-compose textarea', '@work first question')
    await click(first, '.group-compose button')
    await first.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('<b>Inert group reply</b>') && !document.querySelector('.group-working')",
      'one agent reply',
    )
    expect(await first.eval("document.querySelectorAll('.group-history article').length")).toBe(2)
    expect(await first.eval("document.querySelectorAll('.group-history b').length")).toBe(0)
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(1)
    expect(JSON.stringify(w.requests().find(r => r.body['tools'])?.body['messages'])).toContain(
      'Always compare sources',
    )
    await click(first, '.group-page header button')
    await fill(first, '.group-page header input', 'Research')
    await click(first, '.group-page header button[type=submit]')
    await first.waitFor(
      "document.querySelector('.group-row')?.innerText.includes('Research')",
      'sidebar rename',
    )
    await first.waitFor(
      "document.querySelector('.group-history').getBoundingClientRect().height > 60",
      'visible group history',
    )
    await click(first, '.group-manage')
    expect(await first.eval("document.querySelector('.group-choice input[value=work]').checked")).toBe(true)
    await click(first, '.group-choice input[value=work]')
    await click(first, '.group-choice input[value=review]')
    await click(first, '.group-editor button[type=submit]')
    await first.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('Added @review · Removed @work')",
      'the new roster is in the shared history',
    )
  })
  const second = await w.launch()
  await guard(w, second, 'group-reopen-portal', async () => {
    await click(second, '.group-row')
    await second.waitFor(
      "document.querySelector('.group-page h2')?.innerText==='Research' && document.querySelector('.group-history')?.innerText.includes('Inert group reply')",
      'recovered group',
    )
    expect(await second.text('.group-members')).toContain('@review')
    expect(await second.text('.group-members')).not.toContain('@work')
    await click(second, '.group-settings')
    await second.waitFor(
      "document.querySelector('[name=lead]')?.value === 'default' && document.querySelector('[name=notes]')?.value === 'Always compare sources'",
      'restored lead and shared notes',
    )
    await click(second, '.group-settings-actions button[type=button]')
    await fill(second, '.group-compose textarea', '@review Second question')
    await click(second, '.group-compose button')
    await click(second, '.group-working button')
    await second.waitFor(
      "!document.querySelector('.group-working, .group-pause') && document.querySelector('.group-history')?.innerText.includes('Stopped')",
      'group stopped',
    )
    await click(second, '.group-disband')
    await click(second, '.app-dialog-footer button:first-child')
    expect(await second.text('.group-page h2')).toBe('Research')
    await click(second, '.group-disband')
    await click(second, '.app-dialog-footer button[data-variant=danger]')
    await second.waitFor(
      "!document.querySelector('.group-page') && !document.querySelector('.group-row')",
      'a confirmed disband leaves the room and clears the sidebar',
    )
  })
}, 120000)

test('portal: a lead named everyone assigns a message, then takes a failed assignment alone', async () => {
  const w = await World.create(
    [
      { text: 'Pick {"assign":["hermes"]} (see {notes})' },
      { text: 'First response.' },
      { text: '{"assign":["not-in-the-room"]}' },
      { text: 'Second response.' },
    ],
    { aux: 'Routing' },
  )
  world = w
  createPeers(w, ['everyone'])
  appendFileSync(join(w.home, 'profiles', 'everyone', 'profile.yaml'), '\ndisplay_name: Ada\n')
  const app = await w.launch()
  await guard(w, app, 'group-routing', async () => {
    await click(app, '.group-create')
    await fill(app, '.group-editor input[name=name]', 'Design')
    await click(app, '.group-choice input[value=default]')
    await fill(app, '.group-choice:has([value=default]) input:not([type=checkbox])', 'hermes')
    await click(app, '.group-choice input[value=everyone]')
    await fill(app, '.group-choice:has([value=everyone]) input:not([type=checkbox])', 'guide')
    await click(app, '.group-editor button[type=submit]')
    await click(app, '.group-settings')
    const select = async (field: string, value: string) => {
      const target = `document.querySelector('[name=${field}]')`
      await app.waitFor(`!!${target}`, field)
      await app.eval(
        `${target}.value = '${value}'; ${target}.dispatchEvent(new Event('change', {bubbles:true}))`,
      )
    }
    await select('routing', 'lead')
    await select('lead', 'everyone')
    await click(app, '.group-preferences button[type=submit]')
    await app.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('Group settings changed')",
      'lead saved',
    )
    const post = async (text: string, response: string) => {
      await fill(app, '.group-compose textarea', text)
      await click(app, '.group-compose button')
      await app.waitFor(
        `document.querySelector('.group-history')?.innerText.includes('${response}') && !document.querySelector('.group-working')`,
        response,
      )
    }
    await post('First question', 'First response.')
    await post('Second question', 'Second response.')
    const history = await app.text('.group-history')
    expect(history).toContain('Ada gave this to Hermes')
    expect(history).toContain('Ada is taking this')
    expect(history).not.toContain('assign":')
    expect(await app.eval("document.querySelectorAll('.group-history article').length")).toBe(4)
    expect(await app.text('.group-members button:has(.group-lead)')).toContain('@guide')
    expect(await app.text('.group-lead')).toBe('Lead')
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(4)
  })
}, 120_000)

test('portal: paused group resumes after restart and stops without sending the draft', async () => {
  const w = await World.create([{ text: 'Review the draft.' }, { text: 'Peer reviewed.' }], { aux: 'Team' })
  world = w
  createPeers(w, ['work'])
  // Only the hosting profile limits replies. The peer still has the default budget.
  appendFileSync(join(w.home, 'config.yaml'), 'hosted_rooms:\n  discussion:\n    max_messages: 1\n')
  const first = await w.launch()
  await guard(w, first, 'group-pause', async () => {
    await click(first, '.group-create')
    await fill(first, '.group-editor input[name=name]', 'Team')
    await click(first, '.group-choice input[value=default]')
    await click(first, '.group-choice input[value=work]')
    await click(first, '.group-editor button[type=submit]')
    await fill(first, '.group-compose textarea', 'Everyone please review')
    await click(first, '.group-compose button')
    await first.waitFor("!!document.querySelector('.group-pause button:enabled')", 'first pause')
    expect(await first.text('.group-history')).toContain('Review the draft.')
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(1)
  })
  const second = await w.launch()
  await guard(w, second, 'group-continue', async () => {
    await click(second, '.group-row')
    await fill(second, '.group-compose textarea', 'Not ready yet')
    await click(second, '.group-pause button:enabled')
    await second.waitFor(
      "document.querySelector('.group-pause')?.innerText.includes('Paused after 2 messages')",
      'second pause after an additional reply',
    )
    const history = await second.text('.group-history')
    expect(history).toContain('Continued')
    expect(history).toContain('Peer reviewed.')
    expect(await second.eval("document.querySelectorAll('.group-pause').length")).toBe(1)
    await second.screenshot(join(w.dir, 'group-continue.png'))
    await click(second, '.group-pause button:last-child')
    await second.waitFor(
      "!document.querySelector('.group-working, .group-pause') && document.querySelector('.group-history')?.innerText.includes('Stopped')",
      'stop retired the offer to continue',
    )
    expect(await second.eval("document.querySelector('.group-compose textarea').value")).toBe('Not ready yet')
    // Each private member transcript belongs only to the group, including across restarts.
    expect(await second.eval("document.querySelectorAll('.portal-session-item').length")).toBe(0)
    for (const home of [w.home, join(w.home, 'profiles', 'work')]) {
      const db = new Database(join(home, 'state.db'), { readonly: true })
      try {
        expect(db.query('SELECT source, hidden, title FROM sessions').all()).toEqual([
          { source: 'bot_room', hidden: 1, title: expect.stringMatching(/^Group: .+/) },
        ])
      } finally {
        db.close()
      }
    }
    const calls = w.requests().filter(r => r.body['tools'])
    expect(calls).toHaveLength(2)
    expect(JSON.stringify(calls[1]?.body['messages'])).toContain('Review the draft.')
  })
})

test('portal: incomplete group history preserves the draft but blocks sending until retry', async () => {
  const w = await World.create([{ text: 'Confirmed once' }], { aux: 'Notes' })
  world = w
  createPeers(w, ['work'])
  const app = await w.launch()
  await guard(w, app, 'group-history-retry', async () => {
    await click(app, '.group-create')
    await fill(app, '.group-editor input[name=name]', 'Studio')
    await click(app, '.group-choice input[value=default]')
    await click(app, '.group-choice input[value=work]')
    await click(app, '.group-editor button[type=submit]')
    await fill(app, '.group-compose textarea', '@work still drafting')
    await app.eval(`(() => {
      const send = WebSocket.prototype.send
      WebSocket.prototype.send = function (raw) {
        const frame = JSON.parse(raw)
        if (frame.method === 'groups.log') {
          queueMicrotask(() => this.dispatchEvent(new MessageEvent('message', {
            data: JSON.stringify({jsonrpc:'2.0',id:frame.id,error:{code:-32602,message:'History temporarily unavailable',data:{kind:'internal'}}})
          })))
          return
        }
        send.call(this,raw)
      }
      window.releaseHistory = () => { WebSocket.prototype.send = send }
    })()`)
    await app.waitFor(
      "!!document.querySelector('.group-page [role=alert] button')",
      'Retry for stale history',
    )
    expect(await app.eval("document.querySelector('.group-compose button').disabled")).toBe(true)
    expect(await app.eval("document.querySelector('.group-settings').disabled")).toBe(true)
    await app.eval("document.querySelector('.group-compose').requestSubmit()")
    expect(await app.eval("document.querySelector('.group-compose textarea').value")).toBe(
      '@work still drafting',
    )
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(0)
    await app.eval('window.releaseHistory()')
    await click(app, '.group-page [role=alert] button')
    await app.waitFor("document.querySelector('.group-compose button')?.disabled===false", 'fresh group')
    await click(app, '.group-compose button')
    await app.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('Confirmed once')",
      'delivered',
    )
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(1)
  })
}, 120_000)

test('portal: interrupted group sends survive process loss and retry only the original message', async () => {
  const w = await World.create([{ text: 'Read once.' }], { aux: 'Notes' })
  world = w
  createPeers(w, ['work'])
  const app = await w.launch()
  let original = ''
  await guard(w, app, 'group-interrupted', async () => {
    await click(app, '.group-create')
    await fill(app, '.group-editor input[name=name]', 'Workshop')
    await click(app, '.group-choice input[value=default]')
    await click(app, '.group-choice input[value=work]')
    await click(app, '.group-editor button[type=submit]')
    await fill(app, '.group-compose textarea', '@work exact words')
    await app.eval(`(() => {
      const send = WebSocket.prototype.send
      WebSocket.prototype.send = function (raw) {
        const frame = JSON.parse(raw)
        if (frame.method === 'groups.send') {
          window.interrupted = JSON.stringify(frame.params)
          return
        }
        send.call(this,raw)
      }
    })()`)
    await click(app, '.group-compose button')
    original = await app.waitFor<string>('window.interrupted', 'submitted group request')
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(0)
  })
  const next = await w.launch()
  await guard(w, next, 'group-retry', async () => {
    await next.eval(`(() => {
      const send = WebSocket.prototype.send
      window.sentGroups = []
      WebSocket.prototype.send = function (raw) {
        const frame = JSON.parse(raw)
        if (frame.method === 'groups.send') {
          window.sentGroups.push(JSON.stringify(frame.params))
          queueMicrotask(() => this.dispatchEvent(new MessageEvent('message', {
            data: JSON.stringify({jsonrpc:'2.0',id:frame.id,result:{}})
          })))
        }
        send.call(this,raw)
      }
    })()`)
    await click(next, '.group-row')
    await next.waitFor("!!document.querySelector('.group-compose textarea')", 'reopened room')
    expect(await next.text('.group-recovery')).toContain('@work exact words')
    expect(await next.eval('window.sentGroups')).toEqual([])
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(0)
    await fill(next, '.group-compose textarea', 'Newer unsent words')
    expect(await next.eval("document.querySelector('.group-compose button').disabled")).toBe(true)
    await click(next, '.group-retry')
    await next.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('Read once.') && !document.querySelector('.group-recovery')",
      'accepted post despite lost reply',
    )
    expect(await next.eval('window.sentGroups')).toEqual([original])
    expect(await next.eval("document.querySelector('.group-compose textarea').value")).toBe(
      'Newer unsent words',
    )
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(1)
  })
  const final = await w.launch()
  await guard(w, final, 'group-acknowledged', async () => {
    await click(final, '.group-row')
    await final.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('Read once.')",
      'restored accepted post',
    )
    expect(await final.text('.group-recovery')).toBeNull()
    expect(await final.eval("document.querySelectorAll('.group-history article').length")).toBe(2)
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(1)
  })
}, 120_000)

test('portal: a refused group post reopens for editing and only the edited message is sent', async () => {
  const w = await World.create([{ text: 'Edited once.' }], { aux: 'Notes' })
  world = w
  createPeers(w, ['work'])
  const app = await w.launch()
  await guard(w, app, 'group-refusal', async () => {
    await click(app, '.group-create')
    await fill(app, '.group-editor input[name=name]', 'Workshop')
    await click(app, '.group-choice input[value=default]')
    await click(app, '.group-choice input[value=work]')
    await click(app, '.group-editor button[type=submit]')
    await fill(app, '.group-compose textarea', '@work refused words')
    await app.eval(`(() => {
      const send = WebSocket.prototype.send
      WebSocket.prototype.send = function (raw) {
        const frame = JSON.parse(raw)
        if (frame.method === 'groups.send') {
          queueMicrotask(() => this.dispatchEvent(new MessageEvent('message', {
            data: JSON.stringify({jsonrpc:'2.0',id:frame.id,error:{code:-32602,message:'refused',data:{kind:'conflict'}}})
          })))
          return
        }
        send.call(this,raw)
      }
    })()`)
    await click(app, '.group-compose button')
    await app.waitFor(
      "document.querySelector('.group-page [role=alert]')?.innerText.includes('Edit it')",
      'editable refusal',
    )
    expect(await app.eval("document.querySelector('.group-compose textarea').value")).toBe(
      '@work refused words',
    )
  })
  const next = await w.launch()
  await guard(w, next, 'group-edit', async () => {
    await click(next, '.group-row')
    await next.waitFor(
      "document.querySelector('.group-compose textarea')?.value==='@work refused words'",
      'recover refused draft',
    )
    expect(await next.text('.group-recovery')).toBeNull()
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(0)
    await fill(next, '.group-compose textarea', '@work corrected words')
    await click(next, '.group-compose button')
    await next.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('Edited once.')",
      'corrected post',
    )
    expect(await next.text('.group-history')).not.toContain('refused words')
    expect(await next.text('.group-history')).toContain('corrected words')
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(1)
  })
}, 120_000)

test('portal: group file download rechecks viewer access before committing a saved file', async () => {
  const w = await World.create([])
  world = w
  createPeers(w, ['work'])
  const app = await w.launch({ entry: join(import.meta.dir, 'fixture', 'session-picker.mjs') })
  await guard(w, app, 'group-download', async () => {
    await click(app, '.group-create')
    await fill(app, '.group-editor input[name=name]', 'Archives')
    await click(app, '.group-choice input[value=default]')
    await click(app, '.group-choice input[value=work]')
    await click(app, '.group-editor button[type=submit]')
    await app.waitFor("!!document.querySelector('.group-settings')", 'room ready')
    // A file-only post from an older client. The event has no local path or content digest.
    const entry = {
      attachment_id: 'att_' + 'a'.repeat(32),
      name: 'Review notes.txt',
      kind: 'file',
      mime: 'text/plain',
      size: (1 << 20) + 19,
    }
    const bytes = Buffer.alloc(entry.size, 42)
    const digest = createHash('sha256').update(bytes).digest('hex')
    const blob = 'blob_' + 'b'.repeat(32)
    const folder = join(w.home, 'hosted-room-attachments', 'blobs')
    mkdirSync(folder, { recursive: true })
    writeFileSync(join(folder, blob), bytes)
    const target = join(w.userData, entry.name)
    writeFileSync(target, 'keep me')
    const db = new Database(join(w.home, 'state.db'))
    try {
      db.transaction(() => {
        // The gateway may have made main's tables already (its file sweep): write every column they require.
        db.run(
          `CREATE TABLE IF NOT EXISTS hosted_room_attachment_blobs (blob_id,sha256,size,ref_count,created_at)`,
        )
        db.run(`CREATE TABLE IF NOT EXISTS hosted_room_attachments (attachment_id, upload_id, room_id, event_id,
          name, kind, size, mime, blob_id, sha256, state, viewer_access, created_at, updated_at)`)
        db.run(
          'INSERT INTO hosted_room_attachment_blobs (blob_id,sha256,size,ref_count,created_at) VALUES (?,?,?,1,1)',
          [blob, digest, bytes.length],
        )
        db.run(
          `INSERT INTO hosted_room_attachments (attachment_id, upload_id, room_id, event_id, name, kind, size, mime,
            blob_id, sha256, state, viewer_access, created_at, updated_at)
          SELECT ?,'old-upload',room_id,'notes',?,?,?,?,?,?,'committed',1,1,1 FROM hosted_rooms`,
          [entry.attachment_id, entry.name, entry.kind, entry.size, entry.mime, blob, digest],
        )
        db.run(
          `INSERT INTO hosted_room_events (room_id,seq,event_id,kind,actor_json,authority_epoch,payload_json,created_at)
          SELECT room_id,next_seq,'notes','message.user','{"kind":"user","id":"old"}',authority_epoch,?,1 FROM hosted_rooms`,
          [JSON.stringify({ text: '', thread_id: 'notes', attachments: [entry] })],
        )
        db.run('UPDATE hosted_rooms SET next_seq = next_seq + 1')
      })()
      await app.eval(`(() => {
        const send = WebSocket.prototype.send
        WebSocket.prototype.send = function(raw) {
          const {method,params} = JSON.parse(raw)
          if (method === 'groups.download' && params.offset && !window.resume) {
            window.resume = () => send.call(this, raw)
            return
          }
          return send.call(this, raw)
        }
      })()`)
      await click(app, '.group-history .group-file')
      await app.waitFor('!!window.resume', 'first block staged')
      db.run('UPDATE hosted_room_attachments SET viewer_access=0')
      await app.eval('window.resume()')
      await app.waitFor('document.body.innerText.includes("Download failed")', 'viewer revoked')
      expect(readFileSync(target, 'utf8')).toBe('keep me')
      expect(readdirSync(w.userData).some(file => file.startsWith('.hermes-') && file.endsWith('.tmp'))).toBe(
        false,
      )
      db.run('UPDATE hosted_room_attachments SET viewer_access=1')
      await click(app, '.group-history .group-file')
      await until(() => readFileSync(target).equals(bytes) || null, 10000, 'exact original file')
      expect(w.requests()).toHaveLength(0)
    } finally {
      db.close()
    }
  })
}, 120_000)

test('portal: a group turn lost with its gateway waits for Retry, then answers once', async () => {
  // The first member request outlives its gateway: the provider answers it only after the kill.
  const w = await World.create([{ text: 'Lost words.', delay: 20 }, { text: 'Retried words.' }], {
    aux: 'Desk',
  })
  world = w
  createPeers(w, ['work'])
  const first = await w.launch()
  await guard(w, first, 'group-held-lost', async () => {
    await click(first, '.group-create')
    await fill(first, '.group-editor input[name=name]', 'Desk')
    await click(first, '.group-choice input[value=default]')
    await click(first, '.group-choice input[value=work]')
    await click(first, '.group-editor button[type=submit]')
    await fill(first, '.group-compose textarea', '@work check the desk')
    await click(first, '.group-compose button')
    await until(
      () => w.requests().some(r => r.body['tools']) || null,
      30_000,
      'the member turn reached the model',
    )
    const backend = w.backendPid()
    first.process?.kill('SIGKILL')
    process.kill(backend, 'SIGKILL')
  })
  const next = await w.launch()
  await guard(w, next, 'group-held-retry', async () => {
    await click(next, '.group-row')
    await next.waitFor("!!document.querySelector('.group-held')", 'the held turn', 45_000)
    expect(await next.text('.group-held')).toContain('turn has not finished. Retry it?')
    expect(await next.text('.group-history')).toContain('Turn deferred')
    expect(await next.eval("!!document.querySelector('.group-working')")).toBe(false)
    await next.screenshot(join(w.dir, 'group-held.png'))
    await click(next, '.group-held button:first-of-type')
    await next.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('Retried words.') && !document.querySelector('.group-held, .group-working')",
      'the retried answer',
      45_000,
    )
    const history = await next.text('.group-history')
    expect(history).not.toContain('Lost words.')
    expect(history).not.toContain('Agent could not reply.')
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(2)
  })
}, 180_000)

test('portal: a member asks for approval in a group and runs once after Allow once', async () => {
  const w = await World.create(
    [
      { tool_calls: [{ name: 'terminal', arguments: { command: 'rm -rf build-output/' } }] },
      { text: 'The folder is gone.' },
    ],
    { aux: 'Ops' },
  )
  world = w
  createPeers(w, ['work'])
  const app = await w.launch()
  await guard(w, app, 'group-approval', async () => {
    await click(app, '.group-create')
    await fill(app, '.group-editor input[name=name]', 'Ops')
    await click(app, '.group-choice input[value=default]')
    await click(app, '.group-choice input[value=work]')
    await click(app, '.group-editor button[type=submit]')
    await fill(app, '.group-compose textarea', '@work clean the build folder')
    await click(app, '.group-compose button')
    await app.waitFor("!!document.querySelector('.group-approval')", 'the member approval', 60_000)
    const card = await app.text('.group-approval')
    expect(card).toContain('is asking for approval. You decide.')
    expect(card).toContain('rm -rf build-output/')
    expect(
      await app.eval("[...document.querySelectorAll('.group-approval button')].map(b => b.innerText)"),
    ).toEqual(['Allow once', 'Deny'])
    expect(await app.text('.group-working')).toContain('is running')
    await app.screenshot(join(w.dir, 'group-approval.png'))
    await click(app, '.group-approval button:first-of-type')
    await app.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('The folder is gone.') && !document.querySelector('.group-approval, .group-working')",
      'the answer after Allow once',
      60_000,
    )
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(2)
  })
}, 180_000)

test('portal: a file attached in a group reaches the addressed member and downloads from history', async () => {
  const w = await World.create([{ text: 'Read your notes.' }], { aux: 'Files' })
  world = w
  createPeers(w, ['work'])
  const app = await w.launch()
  await guard(w, app, 'group-file', async () => {
    await click(app, '.group-create')
    await fill(app, '.group-editor input[name=name]', 'Garden')
    await click(app, '.group-choice input[value=default]')
    await click(app, '.group-choice input[value=work]')
    await click(app, '.group-editor button[type=submit]')
    await app.waitFor("!!document.querySelector('.group-file-input')", 'the composer')
    await app.eval(`(() => {
      const picker = document.querySelector('.group-file-input')
      const files = new DataTransfer()
      files.items.add(new File(['water the beds'], 'notes.txt', { type: 'text/plain' }))
      picker.files = files.files
      picker.dispatchEvent(new Event('change', { bubbles: true }))
    })()`)
    await app.waitFor(
      "document.querySelector('.group-files')?.innerText.includes('notes.txt')",
      'the file chip',
    )
    await fill(app, '.group-compose textarea', '@work see attached')
    await click(app, '.group-compose button[type=submit]')
    await app.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('Read your notes.') && !document.querySelector('.group-files')",
      'the member answer',
      60_000,
    )
    expect(await app.text('.group-history .group-file')).toContain('notes.txt')
    const call = w.requests().find(r => r.body['tools'])
    // A document reaches the member as main hands it one: named in its turn (the chat path's attachment).
    expect(JSON.stringify(call?.body['messages'])).toContain('notes.txt')
  })
}, 180_000)

test('portal: the asking agent shows its teammate waiting on you, Open fronts the teammate, the row goes once answered', async () => {
  // main's "Waiting on teammates" strip (plugins/hermes-bots/teammate-waits.tsx) over `bots.deliveries`.
  const ask = 'please ask work to clean the build folder'
  const w = await World.create(
    [
      {
        when: ask,
        tool_calls: [
          { name: 'message_agent', arguments: { target: 'work', message: 'Clean the build folder' } },
        ],
      },
      { when: ask, text: 'Asked work.' },
      {
        when: 'Message from',
        tool_calls: [{ name: 'terminal', arguments: { command: 'rm -rf build-output/' } }],
      },
      { when: 'Message from', text: 'The folder is gone.' },
      { when: ask, text: 'Work cleaned it.' },
    ],
    { aux: 'Teammates' },
  )
  world = w
  createPeers(w, ['work'])
  writeFileSync(join(w.home, 'profile.yaml'), 'ui_meta:\n  hermes-bots:\n    title: Chief\n')
  const app = await w.launch()
  await guard(w, app, 'teammate-waits', async () => {
    const chief = await open(app)
    await sendPrompt(app, ask)
    await app.waitFor(
      "!!document.querySelector('[data-slot=teammate-waits] [data-delivery-state=waiting_on_you]')",
      'the teammate waiting on you',
      90_000,
    )
    const strip = await app.text('[data-slot=teammate-waits]')
    expect(strip).toContain('Waiting on teammates')
    expect(strip).toContain('Waiting on you — approve or deny')
    await app.screenshot(join(w.dir, 'teammate-waits.png'))
    await click(app, '[data-slot=teammate-waits] [data-delivery-state=waiting_on_you] button')
    await app.waitFor(`location.hash !== ${JSON.stringify(chief)}`, "the teammate's chat")
    await app.waitFor(`!!document.querySelector('.approval-card')`, 'its approval card', 60_000)
    expect(await app.text('.approval-detail')).toContain('rm -rf build-output/')
    await app.click('.approval-run')
    await app.waitFor(
      "document.body.innerText.includes('The folder is gone.')",
      "the teammate's answer",
      60_000,
    )
    await app.eval(`location.hash = ${JSON.stringify(chief)}`)
    await app.waitFor("document.body.innerText.includes('Work cleaned it.')", 'the woken answer', 60_000)
    await app.waitFor("!document.querySelector('[data-slot=teammate-waits]')", 'the strip to clear', 15_000)
  })
}, 240_000)

test('portal: an agent here asks an agent on another saved machine and is woken with its answer', async () => {
  // main's desktop relay (plugins/hermes-bots/relay.ts): the app tells each gateway the agents on its other saved
  // connections, carries the queued message to the other machine's agent and its answer back.
  const ask = 'please ask scribe for a title'
  const w = await World.create(
    [
      {
        when: ask,
        tool_calls: [
          { name: 'message_agent', arguments: { target: 'scribe', message: 'Title for the spring plan?' } },
        ],
      },
      { when: ask, text: 'Asked scribe.' },
      { when: ask, text: 'Scribe suggests Green Shoots.' },
    ],
    { aux: 'Teammates' },
  )
  world = w
  const lab = await World.create([{ when: 'Message from', text: 'Title: Green Shoots' }], { aux: 'Titles' })
  machines.push(lab)
  createPeers(lab, ['scribe'])
  writeFileSync(
    join(lab.home, 'profiles', 'scribe', 'profile.yaml'),
    'ui_meta:\n  hermes-bots:\n    title: Scribe\n',
  )
  const ensured = spawnSync(HERMES, ['gateway', 'ensure', '--json'], {
    cwd: lab.dir,
    env: { ...process.env, HOME: lab.dir, HERMES_HOME: lab.home },
    timeout: 60_000,
  })
  expect(ensured.status).toBe(0)
  const endpoint = JSON.parse(readFileSync(join(lab.home, 'rpc', 'endpoint.json'), 'utf8')) as {
    http_origin: string
    token: string
  }
  writeFileSync(join(w.home, 'profile.yaml'), 'ui_meta:\n  hermes-bots:\n    title: Chief\n')
  writeFileSync(
    join(w.home, 'gateway-connections.json'),
    JSON.stringify({
      version: 2,
      primary: 'local',
      lastUsed: 'local',
      launchMode: 'primary',
      connections: [
        { id: 'local', kind: 'local', label: 'This device' },
        {
          id: 'lab',
          kind: 'remote',
          label: 'Lab',
          url: endpoint.http_origin,
          authMode: 'token',
          token: { encoding: 'plain', value: endpoint.token },
        },
      ],
    }),
  )
  const app = await w.launch()
  await guard(w, app, 'bot-relay', async () => {
    // The relay told this machine about the lab's agents before anyone asks for one.
    const roster = join(w.home, 'bot_relay', 'roster.json')
    await until(
      () => (existsSync(roster) && readFileSync(roster, 'utf8').includes('"scribe"')) || null,
      60_000,
      'the relay roster',
    )
    expect(readFileSync(roster, 'utf8')).toContain('"Lab"')
    await open(app)
    await sendPrompt(app, ask)
    await app.waitFor(
      "document.body.innerText.includes('Scribe suggests Green Shoots.')",
      'the answer from the other machine',
      120_000,
    )
    // The lab's scribe ran the message once, signed by this machine's agent.
    const asked = lab.requests().filter(r => JSON.stringify(r.body).includes('Title for the spring plan?'))
    expect(asked.length).toBe(1)
    expect(JSON.stringify(asked[0]?.body)).toContain('Chief')
  })
}, 300_000)

/** Another saved machine ("Lab") whose gateway lends its agent to groups hosted here: its gateway runs with a
 *  RoomLink endpoint, and this machine's connections list names it. */
const labMachine = async (w: World, script: Parameters<typeof World.create>[0]): Promise<World> => {
  const lab = await World.create(script, { aux: 'Titles' })
  machines.push(lab)
  const api = await freePort()
  appendFileSync(
    join(lab.home, 'config.yaml'),
    `approvals:\n  mode: manual\ngateway:\n  room_link_url: http://127.0.0.1:${api}\n`,
  )
  appendFileSync(join(lab.home, '.env'), `API_SERVER_KEY=lab-key-0123456789abcdef\nAPI_SERVER_PORT=${api}\n`)
  const ensured = spawnSync(HERMES, ['gateway', 'ensure', '--json'], {
    cwd: lab.dir,
    env: { ...process.env, HOME: lab.dir, HERMES_HOME: lab.home },
    timeout: 60_000,
  })
  expect(ensured.status).toBe(0)
  const endpoint = JSON.parse(readFileSync(join(lab.home, 'rpc', 'endpoint.json'), 'utf8')) as {
    http_origin: string
    token: string
  }
  writeFileSync(
    join(w.home, 'gateway-connections.json'),
    JSON.stringify({
      version: 2,
      primary: 'local',
      lastUsed: 'local',
      launchMode: 'primary',
      connections: [
        { id: 'local', kind: 'local', label: 'This device' },
        {
          id: 'lab',
          kind: 'remote',
          label: 'Lab',
          url: endpoint.http_origin,
          authMode: 'token',
          token: { encoding: 'plain', value: endpoint.token },
        },
      ],
    }),
  )
  return lab
}

test('portal: a new group seats an agent on another saved machine, which answers there', async () => {
  // main's canonical-group-peers.ts: the group is hosted here; the other machine's gateway lends its agent
  // (groups.roomLink, then groups.peer.invite there and groups.peer.register here) and runs its turns.
  const w = await World.create([{ text: 'unused' }], { aux: 'Teams' })
  world = w
  const lab = await labMachine(w, [{ when: 'in a group chat', text: 'Lab agent: Green Shoots.' }])
  createPeers(w, ['work'])
  const app = await w.launch()
  await guard(w, app, 'group-peer', async () => {
    await click(app, '.group-create')
    await fill(app, '.group-editor input[name=name]', 'Across')
    await click(app, '.group-choice input[value=default]')
    // The lab's agent is offered once its gateway said it can lend it.
    await app.waitFor(
      '!!document.querySelector(\'.group-peer input[value="lab/default"]:not([disabled])\')',
      "the lab's agent, ready to join",
      60_000,
    )
    await click(app, '.group-peer input[value="lab/default"]')
    await click(app, '.group-editor button[type=submit]')
    await app.waitFor("!!document.querySelector('.group-compose textarea')", 'the new group', 30_000)
    await fill(app, '.group-compose textarea', '@hermes a title for the spring plan?')
    await click(app, '.group-compose button')
    await app.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('Lab agent: Green Shoots.')",
      "the lab agent's answer",
      120_000,
    )
    // It ran on the lab, once; nothing ran on this machine's model.
    expect(
      lab.requests().filter(r => JSON.stringify(r.body).includes('a title for the spring plan')).length,
    ).toBe(1)
    expect(w.requests().filter(r => r.body['tools'])).toHaveLength(0)
  })
}, 300_000)

test('portal: a group starts again without an agent whose machine went away', async () => {
  // main's canonical-group-peer-join.tsx: a member another machine serves that is away shows why, and "Start new
  // group chat without" makes a group of the others; the original ends once its discussion is stopped.
  const w = await World.create([{ text: 'unused' }], { aux: 'Teams' })
  world = w
  const lab = await labMachine(w, [{ text: 'unused' }])
  createPeers(w, ['work'])
  const app = await w.launch()
  await guard(w, app, 'group-again', async () => {
    await click(app, '.group-create')
    await fill(app, '.group-editor input[name=name]', 'Across')
    await click(app, '.group-choice input[value=default]')
    await click(app, '.group-choice input[value=work]')
    await app.waitFor(
      '!!document.querySelector(\'.group-peer input[value="lab/default"]:not([disabled])\')',
      "the lab's agent, ready to join",
      60_000,
    )
    await click(app, '.group-peer input[value="lab/default"]')
    await click(app, '.group-editor button[type=submit]')
    await app.waitFor("!!document.querySelector('.group-compose textarea')", 'the new group', 30_000)
    const stopped = spawnSync(HERMES, ['gateway', 'stop'], {
      cwd: lab.dir,
      env: { ...process.env, HOME: lab.dir, HERMES_HOME: lab.home },
      timeout: 60_000,
    })
    expect(stopped.status).toBe(0)
    await fill(app, '.group-compose textarea', '@hermes are you there?')
    await click(app, '.group-compose button')
    // The turn is held and the lab's agent shows as away, with the way out.
    await app.waitFor(
      "!!document.querySelector('.group-peer-state button[data-variant=ghost]')",
      'the away row with Start again without',
      120_000,
    )
    await click(app, '.group-peer-state button[data-variant=ghost]')
    await click(app, '.app-dialog-footer button[data-variant=danger]')
    await app.waitFor(
      "document.querySelector('.group-page h2')?.textContent === 'Across 2'",
      'the new group without the lab agent',
      60_000,
    )
    // The new group has the two agents here; the original ended.
    expect(await app.eval("document.querySelectorAll('.group-members .group-member').length")).toBe(2)
    await app.waitFor(
      "[...document.querySelectorAll('.group-row span')].map(n => n.textContent).join('|') === 'Across 2'",
      'the original gone from the list',
      30_000,
    )
  })
}, 300_000)

test('portal: with Agents switched off in the Market, group chats leave the sidebar', async () => {
  // main 7bde1dfe20 and its plugin switch: Bot Mode off hides its surfaces and stops its relay loop.
  const w = await World.create([{ text: 'unused' }])
  world = w
  createPeers(w, ['work'])
  const app = await w.launch()
  await guard(w, app, 'group-switch', async () => {
    await click(app, '.group-create')
    await fill(app, '.group-editor input[name=name]', 'Kept')
    await click(app, '.group-choice input[value=default]')
    await click(app, '.group-choice input[value=work]')
    await click(app, '.group-editor button[type=submit]')
    await app.waitFor(
      "[...document.querySelectorAll('.group-row span')].some(n => n.textContent === 'Kept')",
      'the group row',
    )
    await app.eval('location.hash="#/capabilities"')
    await app.waitFor(
      '!!document.querySelector(\'[data-catalog-card][data-entry-id="hermes-bots"] [role=switch][aria-checked=true]\')',
      'Agents on',
    )
    await app.click('[data-catalog-card][data-entry-id="hermes-bots"] [role=switch]')
    await app.eval('location.hash="#/"')
    await app.waitFor(
      "!document.querySelector('.group-row') && !document.querySelector('.group-create')",
      'no group chats while Agents is off',
    )
  })
}, 120_000)

test("portal: an agent's role is edited from its page and the roster names it so", async () => {
  // main's Edit Profile (plugins/hermes-bots/edit-profile-dialog.tsx): the title is the agent's role and name in Bot
  // Mode (profile.yaml ui_meta.hermes-bots.title); the description is `hermes profile describe`'s.
  const w = await World.create([{ text: 'unused' }])
  world = w
  createPeers(w, ['scribe'])
  const meta = join(w.home, 'profiles', 'scribe', 'profile.yaml')
  writeFileSync(meta, 'ui_meta:\n  hermes-bots:\n    title: Scribe\n    color: "#00f279"\n')
  const app = await w.launch()
  await guard(w, app, 'agent-role', async () => {
    await app.eval('location.hash="#/profiles?edit=scribe"')
    const field = "document.querySelector('.profile-identity-form input[name=display_name]')"
    await app.waitFor(`${field}?.value === 'Scribe'`, 'the current role')
    await fill(app, '.profile-identity-form input[name=display_name]', 'Editor')
    await fill(app, '.profile-identity-form input[name=description]', 'Edits the weekly drafts.')
    await click(app, '.profile-identity-form button[type=submit]')
    await until(
      () => (readFileSync(meta, 'utf8').includes('title: Editor') && readFileSync(meta, 'utf8')) || null,
      20_000,
      'the role saved where main reads it',
    )
    const saved = readFileSync(meta, 'utf8')
    expect(saved).toContain('description: Edits the weekly drafts.')
    expect(saved).toContain('color: "#00f279"') // the rest of its Bot Mode look is kept
    expect(saved).not.toContain('Scribe')
    await app.eval('location.hash="#/"')
    await app.waitFor("document.body.innerText.includes('Editor')", 'the roster under its new role')
  })
}, 120_000)

/** One JSON-RPC call on the world's gateway as another client makes it (its own socket, `gateway attach`). */
const gatewayCall = async (w: World, method: string, params: Record<string, unknown>) => {
  const attached = spawnSync(HERMES, ['gateway', 'attach', '--json'], {
    cwd: w.dir,
    env: { ...process.env, HOME: w.dir, HERMES_HOME: w.home },
    timeout: 60_000,
  })
  expect(attached.status).toBe(0)
  const lines = attached.stdout.toString().trim().split('\n')
  const address = JSON.parse(lines[lines.length - 1] ?? '{}') as { url: string; protocols: string[] }
  const socket = new WebSocket(address.url, address.protocols)
  const replies = new Map<number, (value: { result?: unknown; error?: unknown }) => void>()
  socket.addEventListener('message', event => {
    const frame = JSON.parse(String(event.data)) as { id?: number; result?: unknown; error?: unknown }
    if (frame.id !== undefined) replies.get(frame.id)?.(frame)
  })
  await new Promise(resolve => socket.addEventListener('open', resolve, { once: true }))
  const ask = (id: number, name: string, body: unknown) =>
    new Promise<{ result?: unknown; error?: unknown }>(resolve => {
      replies.set(id, resolve)
      socket.send(JSON.stringify({ jsonrpc: '2.0', id, method: name, params: body }))
    })
  try {
    await ask(1, 'hello', { client: 'test', protocol: 1 })
    const reply = await ask(2, method, params)
    expect(reply.error).toBeUndefined()
    return reply.result as Record<string, unknown>
  } finally {
    socket.close()
  }
}

test('portal: an open group page shows what another client posted at once', async () => {
  const w = await World.create([{ text: 'Work answers the other client.' }])
  world = w
  createPeers(w, ['work'])
  const app = await w.launch()
  await guard(w, app, 'group-push-portal', async () => {
    await click(app, '.group-create')
    await fill(app, '.group-editor input[name=name]', 'Studio')
    await click(app, '.group-choice input[value=default]')
    await click(app, '.group-choice input[value=work]')
    await click(app, '.group-editor button[type=submit]')
    await app.waitFor("document.querySelector('.group-page h2')?.innerText === 'Studio'", 'the new group')
    const { groups } = (await gatewayCall(w, 'groups.list', {})) as {
      groups: { room_id: string; epoch: number; revision: number }[]
    }
    const [group] = groups
    expect(group).toBeDefined()
    // Idle, the page reads its group by itself every 15 s only: main's groups.changed brings the post now.
    await gatewayCall(w, 'groups.send', {
      room_id: group?.room_id,
      epoch: group?.epoch,
      revision: group?.revision,
      request: 'other-client',
      text: '@work from the other client',
    })
    await app.waitFor(
      "document.querySelector('.group-history')?.innerText.includes('Work answers the other client.')",
      "the other client's post and its answer",
      8_000,
    )
  })
})

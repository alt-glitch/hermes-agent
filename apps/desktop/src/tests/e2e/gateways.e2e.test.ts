/** The two real gateways and model providers have separate private homes. A reply
 * from the wrong one is a failure even if the UI looked connected. */
import { Database } from 'bun:sqlite'
import { afterEach, expect, test } from 'bun:test'
import { once } from 'node:events'
import { spawnSync } from 'node:child_process'
import {
  copyFileSync,
  appendFileSync,
  statSync,
  readdirSync,
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs'
import { join } from 'node:path'
import { connect, createServer, type Socket } from 'node:net'
import { startOAuthStandin } from '../../../tests/e2e/fixture/oauth-standin'
import { alive, eventually, script } from '../../../tests/integration/fixtures/workspace'
import { guard, sendPrompt } from './conversation.e2e.test'
import { unsavedChat, draftDecision } from './chat-tabs.e2e.test'
import { dropFile, dragFile } from './flows.e2e.test'
import { choose as chooseProject, project as createProject, fileMenu } from './workspace.e2e.test'
import { AppWindow, HERMES, Page, until, World } from './world'
import { nativePdf, pdfSample } from './pdf'

const worlds: World[] = []
afterEach(() => {
  for (const world of worlds.splice(0)) world.close()
})

// Wait for the new backend as well as the old window or transfer going away.
const localReady = async (app: AppWindow, local: World) => {
  const endpoint = join(local.home, 'rpc', 'endpoint.json')
  await until(() => existsSync(endpoint) || null, 20_000, 'local gateway listening')
  await app.waitFor("!!document.querySelector('[data-composer-input]')", 'local composer')
  expect(await app.eval("window.hermes.invoke('connections.list')")).toMatchObject({ active: 'local' })
}

const launchGateway = (world: World) => {
  const env = { ...process.env, HOME: world.dir, HERMES_HOME: world.home }
  const run = (...args: string[]) => {
    const result = spawnSync(HERMES, args, { env, cwd: world.dir, timeout: 60_000 })
    expect(result.status).toBe(0)
  }
  run('profile', 'create', 'work')
  const work = join(world.home, 'profiles', 'work')
  for (const name of ['config.yaml', '.env']) copyFileSync(join(world.home, name), join(work, name))
  run('gateway', 'ensure', '--json')
  return JSON.parse(readFileSync(join(world.home, 'rpc', 'endpoint.json'), 'utf8')) as {
    http_origin: string
    token: string
  }
}

test.skipIf(process.platform !== 'linux')(
  'gateway teardown ignores another test’s endpoint and linked profile',
  async () => {
    const first = await World.create([])
    const other = await World.create([])
    worlds.push(first, other)
    launchGateway(first)
    launchGateway(other)
    const previous = first.backendPid()
    const survivor = other.backendPid()
    expect(alive(previous) && alive(survivor)).toBe(true)
    copyFileSync(join(other.home, 'rpc', 'endpoint.json'), join(first.home, 'rpc', 'endpoint.json'))
    symlinkSync(other.home, join(first.home, 'profiles', 'redirected'))
    first.close()
    expect(await eventually(() => !alive(previous), 5000)).toBe(true)
    expect(alive(survivor)).toBe(true)
  },
  120_000,
)

const open = async (app: AppWindow) => {
  // The machine row's status button opens its menu; Manage machines leads to the registry.
  const trigger = '.portal-machine-status'
  await app.waitFor(`!!document.querySelector('${trigger}')`, 'the machine menu')
  await app.eval(`document.querySelector('${trigger}').focus()`)
  await app.press('Enter')
  const manage = `[...document.querySelectorAll('[role=menuitem]')].find(item => item.textContent.includes(${JSON.stringify('Manage machines')}))`
  await app.waitFor(`!!${manage}`, 'Manage machines in the machine menu')
  await app.eval(`${manage}.click()`)
  await app.waitFor(
    `location.hash === '#/settings?tab=gateway' && !!document.querySelector('[data-gateway=local]')`,
    'gateway registry',
  )
}

const field = async (app: AppWindow, name: string, value: string) => {
  const selector = '.gateway-editor input[name=' + name + ']'
  await app.waitFor(`!!document.querySelector('${selector}')`, 'gateway ' + name)
  await app.eval(`document.querySelector('${selector}').select()`)
  await app.type(value)
}

const click = async (app: AppWindow, section: string, title: string) => {
  const button = `[...document.querySelectorAll('${section} button')].find(item=>item.innerText.trim()===${JSON.stringify(title)} && !item.disabled)`
  await app.waitFor(`!!(${button})`, title)
  await app.eval(`(${button}).click()`)
}

test('portal: manage remote gateways, reject a bad token and route only to the chosen profile after relaunch', async () => {
  const local = await World.create([{ text: 'local answer' }])
  worlds.push(local)
  const remote = await World.create([{ text: 'remote work profile answer' }], { aux: 'Work on remote' })
  worlds.push(remote)
  const endpoint = launchGateway(remote)
  const env = { HOME: local.dir, USERPROFILE: local.dir }
  const first = await local.launch({
    env,
  })
  const registry = () =>
    JSON.parse(readFileSync(join(local.home, 'gateway-connections.json'), 'utf8')) as {
      primary: string
      connections: unknown[]
    }
  const tools = '.s-mode-save'
  await guard(local, first, 'gateway-add-portal', async () => {
    await first.waitFor("!!document.querySelector('.portal-machine-status')", 'machine status')
    await first.eval("document.querySelector('.portal-machine-status').focus()")
    await first.press('Enter')
    await first.waitFor("!!document.querySelector('.backend-menu')", 'gateway actions')
    expect(
      await first.eval("[...document.querySelectorAll('.backend-menu-tool')].map(b => b.ariaLabel)"),
    ).toEqual(['Reconnect machine', 'Open system panel', 'Restart Hermes'])
    await first.click('.backend-menu-tool[aria-label="Restart Hermes"]')
    await first.waitFor(
      "document.querySelector('[role=dialog]')?.innerText.includes('Restart Hermes on this machine?')",
      'restart confirmation',
    )
    await first.press('Escape')
    await first.waitFor("!document.querySelector('[role=dialog]')", 'restart cancelled')
    await first.press('Escape')
    await first.waitFor("!document.querySelector('.backend-menu')", 'gateway actions dismissed')
    await open(first)
    await first.click('.s-mode-card[data-mode=remote]')
    await field(first, 'label', 'Lab')
    await field(first, 'url', endpoint.http_origin)
    await field(first, 'token', 'refused-token')
    await click(first, tools, 'Test connection')
    await first.waitFor("!!document.querySelector('.gateway-feedback[role=alert]')", 'token refusal')
    expect(registry().connections).toHaveLength(1)
    await field(first, 'token', endpoint.token)
    await click(first, tools, 'Test connection')
    await first.waitFor("!!document.querySelector('.gateway-feedback[role=status]')", 'tested gateway')
    await click(first, tools, 'Save for next restart')
    await first.waitFor("!!document.querySelector('[data-gateway=lab]')", 'saved gateway')
    await first.waitFor(
      "document.querySelector('[data-gateway=lab]').innerText.includes('Primary')",
      'saved primary',
    )
    expect(registry().primary).toBe('lab')
    expect(await first.text('[data-gateway=local]')).toContain('Current')
    await click(first, tools, 'Save and reconnect')
    const work = '.portal-agent-group[aria-label^=Work] .portal-agent-new'
    await first.waitFor(`!!document.querySelector('${work}')`, 'remote secondary profile')
    await first.click(work)
    await sendPrompt(first, 'Which machine owns this work?')
    await first.waitFor("document.body.innerText.includes('remote work profile answer')", 'remote answer')
    expect(await first.eval<string>('location.hash')).toContain('connection=lab&profile=work')
    expect(local.requests()).toHaveLength(0)
    expect(remote.requests().length).toBeGreaterThan(0)
    expect(existsSync(join(local.home, 'profiles', 'work'))).toBe(false)
  })
  const second = await local.launch({ env })
  await guard(local, second, 'gateway-return-portal', async () => {
    await open(second)
    expect(await second.text('[data-gateway=lab]')).toContain('Current')
    await click(second, '[data-gateway=lab]', 'Edit')
    await field(second, 'label', 'Research')
    await click(second, tools, 'Save connection')
    await second.waitFor(
      "document.querySelector('[data-gateway=lab]')?.innerText.includes('Research')",
      'renamed gateway',
    )
    await click(second, '[data-gateway=lab]', 'Remove')
    await click(second, '.app-dialog', 'Remove')
    await second.waitFor(
      "!document.querySelector('[data-gateway=lab]') && !!document.querySelector('[data-composer-input]') && location.hash==='#/'",
      'return to this device',
    )
    expect(registry().primary).toBe('local')
    expect(registry().connections).toHaveLength(1)
    await sendPrompt(second, 'Back here')
    await second.waitFor("document.body.innerText.includes('local answer')", 'local answer')
  })
}, 120_000)

test('portal: imported gateway credentials can be retried without exposing them to the renderer', async () => {
  const local = await World.create([])
  worlds.push(local)
  const url = 'https://locked.example'
  writeFileSync(
    join(local.home, 'gateway-connections.json'),
    JSON.stringify({
      version: 2,
      primary: 'local',
      connections: [
        { id: 'local', kind: 'local', label: 'This device' },
        { id: 'lab', kind: 'remote', label: 'Lab', url, authMode: 'oauth' },
      ],
    }),
  )
  // An invalid value is rejected before Electron safeStorage is called.
  const tokens = join(local.home, 'gateway-connection-tokens.json')
  const raw = JSON.stringify({
    version: 1,
    revision: 1,
    tokens: {},
    unbound: {},
    undecrypted: { [url]: { encoding: 'safeStorage', value: { marker: 'private-keychain-fixture' } } },
  })
  writeFileSync(tokens, raw)
  const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
  await guard(local, app, 'gateway-recovery', async () => {
    await open(app)
    const button = '.s-row[data-kind=gateway-recovery] button'
    await app.waitFor(`!!document.querySelector('${button}')`, 'retry locked import')
    await app.click(button)
    await app.waitFor("document.body.innerText.includes('still locked')", 'failed keychain retry')
    expect(
      await app.eval("window.hermes.invoke('connections.list').then(view=>JSON.stringify(view))"),
    ).not.toContain('private-keychain-fixture')
    expect(readFileSync(tokens, 'utf8')).toBe(raw)
  })
}, 90_000)

test('recover a rejected remote gateway at startup, return locally and repair the saved primary', async () => {
  const local = await World.create([{ text: 'on the local machine' }])
  worlds.push(local)
  const remote = await World.create([{ text: 'on the saved machine' }])
  worlds.push(remote)
  const endpoint = launchGateway(remote)
  const path = join(local.home, 'gateway-connections.json')
  const env = { HOME: local.dir, USERPROFILE: local.dir }
  writeFileSync(
    path,
    JSON.stringify({
      version: 2,
      primary: 'lab',
      lastUsed: 'lab',
      launchMode: 'primary',
      connections: [
        { id: 'local', kind: 'local', label: 'This device' },
        {
          id: 'lab',
          kind: 'remote',
          label: 'Lab',
          url: endpoint.http_origin,
          authMode: 'token',
          token: { encoding: 'plain', value: 'expired-token' },
        },
      ],
    }),
  )
  const box = '.boot-failure input[type=password]'
  const repair = async (app: AppWindow, token: string) => {
    await app.waitFor(`!!document.querySelector('${box}')`, 'replace rejected credential')
    expect(await app.eval<string>(`document.querySelector('${box}').value`)).toBe('')
    await app.eval(`document.querySelector('${box}').focus()`)
    await app.type(token)
    await click(app, '.boot-failure', 'Save and reconnect')
  }
  const first = await local.launch({ env })
  await guard(local, first, 'gateway-fallback', async () => {
    await repair(first, 'another-invalid-token')
    await first.waitFor("!!document.querySelector('.boot-refused')", 'rejected repair attempt')
    expect(readFileSync(path, 'utf8')).toContain('expired-token')
    await click(first, '.boot-failure', 'Local machine')
    await sendPrompt(first, 'Where am I?')
    await first.waitFor("document.body.innerText.includes('on the local machine')", 'local fallback')
    expect((JSON.parse(readFileSync(path, 'utf8')) as { primary: string }).primary).toBe('lab')
    expect(remote.requests()).toHaveLength(0)
  })
  const second = await local.launch({ env })
  await guard(local, second, 'gateway-reauthorize', async () => {
    await repair(second, endpoint.token)
    await sendPrompt(second, 'Where am I now?')
    await second.waitFor("document.body.innerText.includes('on the saved machine')", 'repaired remote')
    expect(remote.requests().length).toBeGreaterThan(0)
    expect(readFileSync(path, 'utf8')).not.toContain('expired-token')
  })
}, 120_000)

/** A private loopback proxy in front of the test gateway. It requires the same
 * access header on HTTP and the renderer's socket upgrade. */
const accessProxy = async (origin: string, onRequest?: () => void) => {
  const remote = new URL(origin)
  const requests: string[] = []
  const sockets = new Set<Socket>()
  let offline = false
  const server = createServer(socket => {
    if (offline) {
      socket.destroy()
      return
    }
    sockets.add(socket)
    socket.on('close', () => sockets.delete(socket))
    socket.on('error', () => socket.destroy())
    let head = ''
    const receive = (chunk: Buffer) => {
      head += chunk.toString('latin1')
      if (!head.includes('\r\n\r\n')) return
      socket.off('data', receive)
      if (!head.startsWith('GET /access/') || !/\r\nx-lab-access: allow-lab\r\n/i.test(head)) {
        requests.push('refused ' + new URL(head.split(' ')[1] ?? '', remote).pathname)
        socket.end('HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
        return
      }
      requests.push(new URL(head.split(' ')[1] ?? '', remote).pathname)
      onRequest?.()
      const target = connect(Number(remote.port), '127.0.0.1')
      target.on('error', () => socket.destroy())
      socket.on('close', () => target.destroy())
      target.on('close', () => socket.destroy())
      const headers = head
        .replace(/^GET \/access\//, 'GET /')
        .replace(/connection: keep-alive/i, 'Connection: close')
      target.write(headers, 'latin1')
      target.pipe(socket)
      socket.pipe(target)
    }
    socket.on('data', receive)
  })
  await new Promise<void>((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolve)
  })
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('Missing proxy address')
  return {
    url: 'http://127.0.0.1:' + address.port + '/access',
    requests,
    drop: () => {
      offline = true
      for (const socket of sockets) socket.destroy()
    },
    resume: () => {
      offline = false
    },
    close: () => {
      for (const socket of sockets) socket.destroy()
      server.close()
    },
  }
}

test('a gateway access header reaches the test, ticket issuer and live WebSocket and stays masked after save', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([{ text: 'connected through lab' }, { text: 'still on lab' }])
  worlds.push(remote)
  const endpoint = launchGateway(remote)
  const proxy = await accessProxy(endpoint.http_origin)
  try {
    const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
    await guard(local, app, 'gateway-access', async () => {
      await open(app)
      await app.click('.s-mode-card[data-mode=remote]')
      await field(app, 'label', 'Lab')
      await field(app, 'url', proxy.url)
      await field(app, 'token', endpoint.token)
      await click(app, '.gateway-editor', 'Add header')
      await field(app, 'headerName', 'X-Lab-Access')
      await field(app, 'headerValue', 'allow-lab')
      await click(app, '.s-mode-save', 'Save and reconnect')
      await app.waitFor(
        "!!document.querySelector('.boot-failure,.gateway-feedback[role=alert]') || (!!document.querySelector('[data-composer-input]') && location.hash==='#/')",
        'remote machine behind access proxy',
      )
      expect(proxy.requests.filter(path => path.startsWith('refused '))).toEqual([])
      await sendPrompt(app, 'Where am I?')
      await app.waitFor("document.body.innerText.includes('connected through lab')", 'remote response')
      expect(proxy.requests).toContain('/access/health')
      expect(proxy.requests).toContain('/access/api/ticket')
      const upgrades = () => proxy.requests.filter(url => url === '/access/api/ws').length
      const initial = upgrades()
      expect(initial).toBeGreaterThanOrEqual(2)
      const chat = await app.eval<string>('location.hash')
      expect(chat).toContain('connection=lab')
      proxy.drop()
      await app.waitFor(
        "document.querySelector('.portal-machine-status .portal-status-value')?.textContent==='Offline'",
        'offline status',
      )
      await app.eval("document.querySelector('.portal-machine-status').focus()")
      await app.press('Enter')
      await app.waitFor(
        "document.querySelector('.backend-menu-state')?.innerText.includes('Inference not ready')",
        'inference unavailable',
      )
      expect(
        await app.eval(`document.querySelector('.backend-menu-tool[aria-label="Restart Hermes"]').disabled`),
      ).toBe(true)
      await app.screenshot(join(local.dir, 'gateway-offline.png'))
      await app.click('.backend-menu-tool[aria-label="Reconnect machine"]')
      await app.waitFor(
        "document.body.innerText.includes('Couldn’t reconnect the machine')",
        'failed manual reconnect',
      )
      await app.press('Escape')
      proxy.resume()
      await app.waitFor(
        "document.querySelector('.portal-machine-status .portal-status-value')?.textContent==='Connected'",
        'automatic recovery after failed reconnect',
      )
      expect(upgrades()).toBeGreaterThan(initial)
      expect(await app.eval<string>('location.hash')).toBe(chat)
      await sendPrompt(app, 'Can you still hear me?')
      await app.waitFor("document.body.innerText.includes('still on lab')", 'reply on the recovered gateway')
      expect(local.requests()).toHaveLength(0)
      expect(proxy.requests.filter(path => path.startsWith('refused '))).toEqual([])
      await open(app)
      await click(app, '[data-gateway=lab]', 'Edit')
      await app.waitFor("!!document.querySelector('input[name=headerValue]')", 'saved proxy header')
      expect(await app.eval("document.querySelector('input[name=headerName]').value")).toBe('X-Lab-Access')
      expect(await app.eval("document.querySelector('input[name=headerValue]').value")).toBe('')
      await click(app, '.s-mode-save', 'Test connection')
      await app.waitFor(
        "!!document.querySelector('.gateway-feedback[role=status]')",
        'reuse the saved proxy header',
      )
    })
  } finally {
    proxy.close()
  }
}, 120_000)

const useLab = (local: World, endpoint: ReturnType<typeof launchGateway>, proxy?: string) => {
  writeFileSync(
    join(local.home, 'gateway-connections.json'),
    JSON.stringify({
      version: 2,
      primary: 'lab',
      lastUsed: 'lab',
      launchMode: 'primary',
      connections: [
        { id: 'local', kind: 'local', label: 'This device' },
        {
          id: 'lab',
          kind: 'remote',
          label: 'Lab',
          url: proxy ?? endpoint.http_origin,
          ...(proxy ? { headers: { 'X-Lab-Access': 'allow-lab' } } : {}),
          authMode: 'token',
          token: { encoding: 'plain', value: endpoint.token },
        },
      ],
    }),
  )
}

test('portal: a detached session follows its remote owner and closes on gateway switch', async () => {
  const local = await World.create([])
  const remote = await World.create([{ text: 'Stored only at the lab.' }])
  worlds.push(local, remote)
  remote.seed('Lab window')
  useLab(local, launchGateway(remote))
  const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
  await guard(local, app, 'remote-window', async () => {
    const row =
      "[...document.querySelectorAll('.portal-session-open')].find(item=>item.innerText.includes('Lab window'))"
    await app.waitFor(`!!(${row})`, 'remote chat')
    const existing = new Set((await AppWindow.targets(app.port)).map(page => page.webSocketDebuggerUrl))
    await app.eval(
      `${row}.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,ctrlKey:true,shiftKey:true}))`,
    )
    const target = await until(
      async () =>
        (await AppWindow.targets(app.port)).find(
          page => page.type === 'page' && !existing.has(page.webSocketDebuggerUrl),
        ),
      15000,
      'open remote session window',
    )
    const other = new AppWindow(await Page.open(target.webSocketDebuggerUrl, target.url), app.port)
    try {
      await other.waitFor(
        "window.hermes?.boot.window.target?.gateway==='lab' && location.hash.includes('connection=lab') && document.querySelector('.thread-scroll')?.innerText.includes('Stored only at the lab.')",
        'remote owner retained',
      )
      await other.screenshot(join(local.dir, 'lab-window.png'))
      await app.eval("void window.hermes.invoke('connections.select',{id:'local'})")
      await until(
        async () =>
          (await AppWindow.targets(app.port)).some(
            page => page.webSocketDebuggerUrl === target.webSocketDebuggerUrl,
          )
            ? null
            : true,
        20000,
        'previous gateway session window closes',
      )
      await localReady(app, local)
      expect(local.requests()).toHaveLength(0)
    } finally {
      other.page.close()
    }
  })
}, 120_000)

test('portal: an OS drop uploads the file to a remote chat and a picker adds bytes without device paths', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([{ text: 'Received the notes.' }], { aux: 'Notes' })
  worlds.push(remote)
  useLab(local, launchGateway(remote))
  const file = join(local.dir, 'notes.txt')
  const text = 'Only on this device.\n'
  writeFileSync(file, text)
  const picked = join(local.dir, 'Picked file.txt')
  writeFileSync(picked, 'Selected via picker.')
  const app = await local.launch({
    entry: join(import.meta.dir, 'fixture', 'session-picker.mjs'),
    env: { HERMES_TEST_PROJECT_FOLDER: picked },
  })
  await guard(local, app, 'remote-drop', async () => {
    await app.eval(`(() => {
      const send = WebSocket.prototype.send
      window.uploads = []
      WebSocket.prototype.send = function(raw) {
        const frame = JSON.parse(raw)
        if (frame.method?.startsWith('attachments.')) window.uploads.push([frame.method, frame.params])
        return send.call(this, raw)
      }
    })()`)
    await app.eval(`(() => {
      const read = File.prototype.arrayBuffer
      File.prototype.arrayBuffer = async function () {
        File.prototype.arrayBuffer = read
        const bytes = await read.call(this)
        await new Promise(resolve => window.completeRead = resolve)
        return bytes
      }
    })()`)
    await dragFile(app, file)
    await app.waitFor('!!window.completeRead', 'held device bytes')
    await app.click('.composer-upload button')
    await app.eval('window.completeRead()')
    await dropFile(app, file)
    await app.eval(`document.querySelector('button[aria-label="Add files or links"]').focus()`)
    await app.press('Enter')
    await app.waitFor('!!document.querySelector(".attach-menu-item")', 'files and photos')
    await app.click('.attach-menu-item')
    await app.waitFor('document.querySelectorAll(".composer-attachment").length === 2', 'picked file')
    expect(await app.eval('window.uploads')).toEqual([
      ['attachments.put', { name: 'notes.txt', mime: 'text/plain', data: btoa(text) }],
      [
        'attachments.put',
        { name: 'Picked file.txt', mime: 'text/plain', data: btoa('Selected via picker.') },
      ],
    ])
    await sendPrompt(app, 'Read these notes.')
    await app.waitFor("document.body.innerText.includes('Received the notes.')", 'remote answer')
    await app.waitFor('!!document.querySelector("button.prompt-attachment:enabled")', 'uploaded file')
    await app.click('button.prompt-attachment')
    await app.waitFor(
      'document.querySelector(".library-preview pre")?.textContent.includes("Only on this device.")',
      'uploaded bytes in the remote chat',
    )
    expect(local.requests()).toHaveLength(0)
  })
}, 120_000)

test('portal: browse the remote project, reject a stale file and refresh a replaced folder', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([{ text: 'Project on the lab machine.' }])
  worlds.push(remote)
  remote.seed('Browse lab notes')
  const project = join(remote.dir, 'Project')
  const notes = join(project, 'My notes')
  const path = join(notes, 'plan.md')
  const privateFile = join(local.dir, 'private.txt')
  mkdirSync(notes, { recursive: true })
  writeFileSync(privateFile, 'Private local text')
  writeFileSync(path, '**Lab plan**')
  writeFileSync(join(project, 'summary #1.txt'), 'Gateway summary')
  writeFileSync(join(project, '.env'), 'Hidden text')
  const db = new Database(join(remote.home, 'state.db'))
  db.run('UPDATE sessions SET cwd=?', [project])
  db.close()
  useLab(local, launchGateway(remote))
  const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
  await guard(local, app, 'remote-project', async () => {
    const title = `[...document.querySelectorAll('.portal-session-open')].find(el=>el.innerText.trim()==='Browse lab notes')`
    await app.waitFor(`!!(${title})`, 'the remote project chat')
    await app.eval(`(${title}).click()`)
    await app.waitFor("document.body.innerText.includes('Project on the lab machine.')", 'project transcript')
    expect(await app.eval<string>('location.hash')).toContain('connection=lab')
    await app.click('button[aria-label="Show right sidebar"]')
    const preview = async () => {
      const folder = '.workspace-remote button[title="My notes"]'
      const note = '.workspace-remote button[title="My notes/plan.md"]'
      await app.waitFor(`!!document.querySelector('${folder}')`, 'remote folder')
      expect(await app.text('.workspace-remote')).not.toContain('.env')
      await app.click(folder)
      await app.waitFor(`!!document.querySelector('${note}')`, 'nested file')
      await app.click(note)
    }
    const markdown = 'document.querySelector(".workspace-preview [data-streamdown=strong]")?.textContent'
    const error = 'document.querySelector(".workspace-preview [role=alert]")?.innerText'
    await preview()
    await app.waitFor(markdown + '==="Lab plan"', 'remote Markdown')
    await fileMenu(app, 'My notes', 'Copy path')
    expect(await app.eval("window.hermes.invoke('clipboard.readText')")).toBe(notes)
    await fileMenu(app, 'plan.md', 'Copy relative path')
    expect(await app.eval("window.hermes.invoke('clipboard.readText')")).toBe('My notes/plan.md')
    const summary = '.workspace-remote button[title="summary #1.txt"]'
    await app.click(summary)
    await app.waitFor(
      "document.querySelector('.workspace-preview pre')?.textContent==='Gateway summary'",
      'second file',
    )
    const tabs = "document.querySelectorAll('.workspace-file-tabs [role=tab]').length"
    expect(await app.eval(tabs)).toBe(2)
    await app.click('button[aria-label="Hide right sidebar"]')
    await app.waitFor("!document.querySelector('.workspace-panel')", 'hidden remote tree')
    writeFileSync(join(project, 'summary #1.txt'), 'Updated on gateway')
    await app.click('button[aria-label="Show right sidebar"]')
    await app.waitFor(
      "document.querySelector('.workspace-preview pre')?.textContent==='Updated on gateway'",
      'refetch when visible',
    )
    expect(await app.eval(tabs)).toBe(2)
    await app.eval("document.querySelector('.workspace-file-tabs [aria-selected=true]').focus()")
    for (const type of ['rawKeyDown', 'keyUp']) {
      // oxlint-disable-next-line no-await-in-loop -- one key press
      await app.page.call('Input.dispatchKeyEvent', {
        type,
        key: 'ArrowLeft',
        code: 'ArrowLeft',
        windowsVirtualKeyCode: 37,
      })
    }
    await app.waitFor(markdown + '==="Lab plan"', 'back to first preview')
    expect(
      await app.eval("!!document.querySelector('.workspace-file-pin, .workspace-preview .cm-editor')"),
    ).toBe(false)
    await app.screenshot(join(local.dir, 'remote-project.png'))
    await app.click('.workspace-file-tabs [aria-label="Close summary #1.txt"]')
    await app.waitFor(tabs + '===1', 'other tab closed')
    await app.click('.workspace-remote button[title="My notes"]')
    await app.waitFor(
      '!!document.querySelector(\'.workspace-remote button[title="My notes/plan.md"]\')',
      'reopen folder',
    )
    await app.click('.workspace-preview button:has(.codicon-close)')
    await app.waitFor(tabs + '===0', 'all remote previews closed')
    renameSync(path, join(notes, 'saved.md'))
    symlinkSync(privateFile, path)
    await app.click('.workspace-remote button[title="My notes/plan.md"]')
    await app.waitFor(error + '?.includes("unavailable")', 'stale link blocked')
    expect(await app.text('.workspace-panel')).not.toContain('Private local text')

    renameSync(project, join(remote.dir, 'retired'))
    mkdirSync(notes, { recursive: true })
    writeFileSync(path, '**Reopened project**')
    await click(app, '.workspace-source', 'Retry')
    await app.waitFor(error + '?.includes("workspace changed")', 'a stale directory must be refreshed')
    expect(await app.text('.workspace-panel')).not.toContain('Reopened project')
    await app.click('.workspace-panel button[aria-label="Refresh tree"]')
    await preview()
    await app.waitFor(markdown + '==="Reopened project"', 'new preview after refresh')
    expect(await app.eval(tabs)).toBe(1)
    expect(local.requests()).toHaveLength(0)
  })
}, 120_000)

const remoteEntry = (path: string) => '.workspace-remote button[title="' + path + '"]'

test('portal: download a gateway workspace file beyond the preview limit and discard interrupted saves', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([{ text: 'Here are the files.' }])
  worlds.push(remote)
  const folder = createProject(remote, 'Reports')
  const name = 'ledger #1.bin'
  const source = join(folder, name)
  const original = Buffer.alloc(16 * 1024 * 1024 + 33, 37)
  writeFileSync(source, original)
  const endpoint = launchGateway(remote)
  const proxy = await accessProxy(endpoint.http_origin)
  try {
    useLab(local, endpoint, proxy.url)
    const app = await local.launch({ entry: join(import.meta.dir, 'fixture', 'session-picker.mjs') })
    await guard(local, app, 'remote-file-download', async () => {
      const target = join(local.userData, name)
      const held = () =>
        readdirSync(local.userData).some(file => file.startsWith('.hermes-') && file.endsWith('.tmp'))
      writeFileSync(target, 'keep me')
      await app.waitFor(
        "!!document.querySelector('[data-status-item=workspace-cwd] button')",
        'remote workspace',
      )
      await chooseProject(app, 'Reports')
      await sendPrompt(app, 'Find the report.')
      await app.waitFor("document.body.innerText.includes('Here are the files.')", 'remote transcript')
      await app.click('button[aria-label="Show right sidebar"]')
      const ready = "!!document.querySelector('" + remoteEntry(name) + "')"
      await app.waitFor(ready, 'remote report')
      await app.eval(`(() => {
        const send=WebSocket.prototype.send
        window.hold=true
        window.blocks=[]
        WebSocket.prototype.send=function(raw){
          const frame=JSON.parse(raw)
          if(frame.method==='files.download'){
            window.blocks.push(frame.params.offset)
            if(frame.params.offset>0 && window.hold){
              window.resume=()=>send.call(this,raw)
              return
            }
          }
          return send.call(this,raw)
        }
      })()`)
      await fileMenu(app, name, 'Download')
      await app.waitFor('!!window.resume', 'workspace transfer staged')
      expect(held()).toBe(true)
      expect(readFileSync(target, 'utf8')).toBe('keep me')
      appendFileSync(source, 'a newer version')
      await app.eval('window.hold=false; window.resume(); window.resume=null')
      await app.waitFor('document.body.innerText.includes("Download failed")', 'stale workspace file refused')
      expect(held()).toBe(false)
      expect(readFileSync(target, 'utf8')).toBe('keep me')
      writeFileSync(source, original)
      await app.click('.workspace-panel button[aria-label="Refresh tree"]')
      await app.waitFor(ready, 'fresh file version')
      await app.eval('window.blocks=[]')
      await fileMenu(app, name, 'Download')
      expect(await eventually(() => statSync(target).size === original.length, 15000)).toBe(true)
      expect(readFileSync(target).equals(original)).toBe(true)
      expect(await app.eval('window.blocks')).toEqual(Array.from({ length: 17 }, (_, i) => i * 1024 * 1024))
      expect(await app.eval("!!document.querySelector('.workspace-preview')")).toBe(false)
      await app.click(remoteEntry('marker.txt'))
      const download = '.workspace-preview button[aria-label="Download"]'
      await app.waitFor("!!document.querySelector('" + download + "')", 'download displayed preview')
      writeFileSync(join(folder, 'marker.txt'), 'superseded')
      await app.click(download)
      const displayed = join(local.userData, 'marker.txt')
      expect(await eventually(() => existsSync(displayed), 5000)).toBe(true)
      expect(readFileSync(displayed, 'utf8')).toBe('Reports file contents')
      await app.eval('window.hold=true')
      await fileMenu(app, name, 'Download')
      await app.waitFor('!!window.resume', 'another transfer pending')
      proxy.drop()
      await app.waitFor("!document.querySelector('.workspace-remote')", 'offline')
      expect(await eventually(() => !held(), 5000)).toBe(true)
      expect(readFileSync(target).equals(original)).toBe(true)
      proxy.resume()
      await app.waitFor(ready, 'workspace available after reconnect')
      expect(held()).toBe(false)
      expect(local.requests()).toHaveLength(0)
    })
  } finally {
    proxy.close()
  }
}, 120_000)

test('portal: rename on the gateway follows previews and rejects stale selections or name collisions', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([{ text: 'Rename in this project.' }])
  worlds.push(remote)
  remote.seed('Edit names')
  const project = join(remote.dir, 'Lab')
  const notes = join(project, 'notes')
  const draft = join(notes, 'draft.txt')
  const shared = join(notes, 'shared.txt')
  mkdirSync(notes, { recursive: true })
  writeFileSync(shared, 'Existing report')
  writeFileSync(draft, 'Private report')
  const db = new Database(join(remote.home, 'state.db'))
  db.run('UPDATE sessions SET cwd=?', [project])
  db.close()
  const endpoint = launchGateway(remote)
  const proxy = await accessProxy(endpoint.http_origin)
  try {
    useLab(local, endpoint, proxy.url)
    const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
    await guard(local, app, 'remote-rename', async () => {
      const title =
        "[...document.querySelectorAll('.portal-session-open')].find(el=>el.innerText.trim()==='Edit names')"
      await app.waitFor('!!(' + title + ')', 'the remote chat')
      await app.eval('(' + title + ').click()')
      await app.waitFor("document.body.innerText.includes('Rename in this project.')", 'remote transcript')
      await app.click('button[aria-label="Show right sidebar"]')
      const input = 'document.querySelector(\'.app-dialog input[aria-label="New name"]\')'
      const error = "document.querySelector('.app-dialog [role=alert]')?.textContent"
      const selected = "document.querySelector('.workspace-file-tabs [aria-selected=true]')?.title"
      const content = "document.querySelector('.workspace-preview pre')?.textContent"
      const show = async (path: string) => {
        await app.waitFor("!!document.querySelector('" + remoteEntry(path) + "')", 'remote ' + path)
        await app.click(remoteEntry(path))
      }
      const rename = async (name: string) => {
        await app.waitFor('!!' + input, 'rename dialog')
        await app.eval(input + '.select()')
        await app.type(name)
        await app.press('Enter')
      }
      await show('notes')
      await show('notes/draft.txt')
      await app.waitFor(content + "==='Private report'", 'remote preview')
      await app.eval("document.querySelector('" + remoteEntry('notes/draft.txt') + "').focus()")
      await app.page.call('Input.dispatchKeyEvent', {
        type: 'rawKeyDown',
        key: 'F2',
        code: 'F2',
        windowsVirtualKeyCode: 113,
      })
      await app.page.call('Input.dispatchKeyEvent', {
        type: 'keyUp',
        key: 'F2',
        code: 'F2',
        windowsVirtualKeyCode: 113,
      })
      await app.waitFor(input + "?.value==='draft.txt'", 'keyboard rename')
      await app.press('Escape')
      await app.waitFor('!' + input, 'cancelled rename')
      await fileMenu(app, 'draft.txt', 'Rename…')
      await rename('shared.txt')
      await app.waitFor(error + "?.includes('already taken')", 'name collision')
      expect(readFileSync(shared, 'utf8')).toBe('Existing report')
      expect(readFileSync(draft, 'utf8')).toBe('Private report')
      renameSync(draft, join(notes, 'first.txt'))
      writeFileSync(draft, 'Replacement')
      await rename('done.txt')
      await app.waitFor(error + "?.includes('entry changed')", 'replaced source')
      expect(existsSync(join(notes, 'done.txt'))).toBe(false)
      await app.press('Escape')
      await app.waitFor('!' + input, 'dismissed error')
      await app.click('.workspace-panel button[aria-label="Refresh tree"]')
      await show('notes')
      await show('notes/draft.txt')
      await app.waitFor(content + "==='Replacement'", 'refreshed contents')
      await fileMenu(app, 'draft.txt', 'Rename…')
      await rename('done.txt')
      await app.waitFor(selected + "==='notes/done.txt' && " + content + "==='Replacement'", 'renamed tab')
      await fileMenu(app, 'notes', 'Rename…')
      await rename('reports')
      await app.waitFor(
        selected + "==='reports/done.txt' && " + content + "==='Replacement'",
        'renamed parent',
      )
      expect(readFileSync(join(project, 'reports', 'first.txt'), 'utf8')).toBe('Private report')
      expect(readFileSync(join(project, 'reports', 'shared.txt'), 'utf8')).toBe('Existing report')
      await app.waitFor(
        "!!document.querySelector('" + remoteEntry('reports/done.txt') + "')",
        'kept expanded',
      )
      await app.screenshot(join(local.dir, 'remote-renamed.png'))
      await fileMenu(app, 'reports', 'Rename…')
      await app.waitFor(input + "?.value==='reports'", 'pending decision')
      proxy.drop()
      await app.waitFor(
        "!document.querySelector('.app-dialog,.workspace-remote,.workspace-preview')",
        'old selection retired',
      )
      proxy.resume()
      await show('reports')
      await show('reports/done.txt')
      await app.waitFor(content + "==='Replacement'", 'new listing after reconnect')
      expect(await app.eval('!!' + input)).toBe(false)
      expect(local.requests()).toHaveLength(0)
    })
  } finally {
    proxy.close()
  }
}, 120_000)

test('portal: a disconnected workspace drops its file preview and reloads the tree on reconnect', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([{ text: 'A project on the gateway.' }])
  worlds.push(remote)
  const folder = createProject(remote, 'Gateway project')
  writeFileSync(join(folder, 'remote-report.pdf'), pdfSample())
  const endpoint = launchGateway(remote)
  const proxy = await accessProxy(endpoint.http_origin)
  try {
    useLab(local, endpoint, proxy.url)
    const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
    await guard(local, app, 'gateway-workspace-reconnect', async () => {
      await app.waitFor(
        "!!document.querySelector('[data-status-item=workspace-cwd] button')",
        'remote workspace',
      )
      await chooseProject(app, 'Gateway project')
      await sendPrompt(app, 'Open the project.')
      await app.waitFor("document.body.innerText.includes('A project on the gateway.')", 'remote session')
      await app.click('button[aria-label="Show right sidebar"]')
      const marker = '.workspace-remote button[title="marker.txt"]'
      await app.waitFor(`!!document.querySelector('${marker}')`, 'remote file')
      await app.click(marker)
      await app.waitFor(
        "document.querySelector('.workspace-preview pre')?.textContent==='Gateway project file contents'",
        'preview loaded',
      )
      proxy.drop()
      await app.waitFor(
        "document.querySelector('.workspace-panel')?.innerText.includes('Offline') && !document.querySelector('.workspace-preview, .workspace-remote')",
        'disconnected files and downloads removed',
        5000,
      )
      renameSync(join(folder, 'marker.txt'), join(folder, 'new.txt'))
      proxy.resume()
      await app.waitFor(
        `!!document.querySelector('.workspace-remote button[title="new.txt"]')`,
        'new listing after reconnect',
      )
      expect(await app.eval(`!!document.querySelector('${marker}, .workspace-preview')`)).toBe(false)
      expect(await app.eval("!!document.querySelector('.workspace-file-tabs')")).toBe(false)
      await app.click('.workspace-remote button[title="remote-report.pdf"]')
      await nativePdf(app)
      await app.screenshot(join(local.dir, 'pdf-remote.png'))
      proxy.drop()
      await app.waitFor(
        "document.querySelector('.workspace-panel')?.innerText.includes('Offline') && !document.querySelector('iframe.workspace-pdf')",
        'disconnected PDF disappears',
        5000,
      )
      expect(local.requests()).toHaveLength(0)
    })
  } finally {
    proxy.close()
  }
}, 120_000)

test('remote artifact library uses the delivering profile for thumbnails, Markdown and access checks', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create(
    dir => {
      const home = join(dir, 'home', 'profiles', 'work')
      const outputs = join(home, 'cache', 'generated')
      return [
        {
          text: [
            'The remote drawings are ready.',
            'MEDIA:' + join(outputs, 'sample.svg'),
            'MEDIA:' + join(outputs, 'brief.md'),
            'MEDIA:' + join(home, 'config.yaml'),
          ].join('\n'),
        },
      ]
    },
    { aux: 'Remote library' },
  )
  worlds.push(remote)
  const endpoint = launchGateway(remote)
  const outputs = join(remote.home, 'profiles', 'work', 'cache', 'generated')
  mkdirSync(outputs, { recursive: true })
  writeFileSync(
    join(outputs, 'sample.svg'),
    '<svg xmlns="http://www.w3.org/2000/svg" width="42" height="31"><circle r="12"/></svg>',
  )
  writeFileSync(
    join(outputs, 'brief.md'),
    '**Gateway document**\n\n[remote link](https://example.org/hidden)',
  )
  const proxy = await accessProxy(endpoint.http_origin)
  try {
    useLab(local, endpoint, proxy.url)
    const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
    await guard(local, app, 'artifact-remote', async () => {
      const work = '.portal-agent-group[aria-label^=Work] .portal-agent-new'
      await app.waitFor(`!!document.querySelector('${work}')`, 'the remote profile')
      await app.click(work)
      await sendPrompt(app, 'Prepare the remote drawings')
      await app.waitFor(
        'document.body.innerText.includes("The remote drawings are ready.") && !document.querySelector(\'[aria-label="Stop"]\')',
        'the remote reply',
      )
      const original = await app.eval<string>('location.hash')
      expect(original).toContain('connection=lab&profile=work')
      await app.click('.portal-rail button[aria-label="Library"]')
      await app.waitFor('document.querySelector(".library-tile img")?.naturalWidth===42', 'remote thumbnail')
      await app.click('.library-page button[title="config.yaml"]')
      await app.waitFor(
        'document.querySelector(".library-preview [role=alert]")?.innerText.includes("no longer available")',
        'blocked credential reference',
      )
      await app.press('Escape')
      await app.waitFor('!document.querySelector(".library-preview")', 'closed refusal')
      await app.click('.library-page button[title="brief.md"]')
      await app.waitFor(
        'document.querySelector(".library-preview [data-streamdown=strong]")?.textContent==="Gateway document"',
        'inert Markdown from remote profile',
      )
      expect(
        await app.eval(
          '!!document.querySelector(".library-preview a, .library-preview .workspace-heading, .library-preview .codicon-folder-opened")',
        ),
      ).toBe(false)
      await app.click('.library-mode button:last-child')
      await app.waitFor(
        'document.querySelector(".library-detail pre code")?.textContent.includes("**Gateway document**")',
        'source uses the same remote profile',
      )
      proxy.drop()
      await app.waitFor(
        '!!document.querySelector(".library-preview") && !document.querySelector(".library-tile img, .library-preview [data-streamdown=strong], .library-preview pre code, .library-preview .codicon-desktop-download")',
        'no remote bytes or downloads while offline',
      )
      writeFileSync(join(outputs, 'brief.md'), '**New remote bytes**')
      proxy.resume()
      await app.waitFor(
        'document.querySelector(".library-detail pre code")?.textContent==="**New remote bytes**"',
        'the recovered source replaces every cached byte',
      )
      await app.click('.library-mode button:first-child')
      await app.waitFor(
        'document.querySelector(".library-preview [data-streamdown=strong]")?.textContent==="New remote bytes" && document.querySelector(".library-tile img")?.naturalWidth===42',
        'fresh preview on the recovered profile',
      )
      await app.click('.library-preview button[aria-label="Open chat"]')
      await app.waitFor('location.hash===' + JSON.stringify(original), 'the original remote chat')
      expect(local.requests()).toHaveLength(0)
    })
  } finally {
    proxy.close()
  }
}, 120_000)

test('Hermes Cloud lists a team, remembers a machine disconnect, and connects through an audience-bound exchange', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([{ text: 'team gateway replied' }])
  worlds.push(remote)
  const endpoint = launchGateway(remote)
  const audiences: string[] = []
  let fetched = 0
  const server = startOAuthStandin({
    agents: () => {
      fetched++
      return Response.json({
        org: { id: 'team', name: 'Lab team' },
        userId: 'test',
        agents: [
          {
            id: 'owl',
            name: 'Night owl',
            status: 'RUNNING',
            dashboardUrl: endpoint.http_origin,
            isSleeping: true,
          },
          { id: 'fox', name: 'New fox', status: 'STARTING', dashboardUrl: null },
        ],
      })
    },
    exchange: audience => {
      audiences.push(audience)
      return audience === 'agent:owl' ? endpoint.token : null
    },
  })
  try {
    const app = await local.launch({
      env: { HOME: local.dir, USERPROFILE: local.dir, HERMES_PORTAL_BASE_URL: server.url },
    })
    const machine = '[data-cloud-machine=owl]'
    await guard(local, app, 'gateway-cloud', async () => {
      await open(app)
      await app.click('.s-mode-card[data-mode=cloud]')
      await click(app, '.s-row-control', 'Sign in')
      await app.waitFor(
        "document.querySelector('[data-cloud-machine=owl]')?.innerText.includes('Sleeping')",
        'team machine',
      )
      expect(await app.text('[data-cloud-machine=fox]')).toContain('Starting')
      expect(await app.text('[data-gateway=night-owl]')).toContain(endpoint.http_origin)
      await click(app, machine, 'Disconnect')
      await click(app, '.app-dialog', 'Disconnect')
      await app.waitFor("!document.querySelector('[data-gateway=night-owl]')", 'machine disconnected')
      const before = fetched
      await click(app, '.s-section-aside', 'Refresh')
      await app.waitFor(
        "document.querySelector('[data-cloud-machine=owl]')?.innerText.includes('Disconnected')",
        'disconnect persisted',
      )
      expect(fetched).toBeGreaterThan(before)
      expect(audiences).toEqual([])
      await click(app, machine, 'Reconnect')
      await app.waitFor("!!document.querySelector('[data-gateway=night-owl]')", 'gateway restored')
      await click(app, machine, 'Connect')
      await app.waitFor(
        "!!document.querySelector('[data-composer-input]') && location.hash==='#/'",
        'team gateway',
      )
      await sendPrompt(app, 'Which team?')
      await app.waitFor("document.body.innerText.includes('team gateway replied')", 'team answer')
      expect(audiences).toEqual(['agent:owl'])
      expect(local.requests()).toHaveLength(0)
      expect(remote.requests().length).toBeGreaterThan(0)
    })
  } finally {
    server.stop()
  }
}, 120_000)

const fieldValue = (key: string) => "document.querySelector('.gateway-editor input[name=" + key + "]')?.value"

test('SSH host selection fills profile defaults and never carries another host’s key across', async () => {
  const local = await World.create([])
  worlds.push(local)
  const config = join(local.dir, '.ssh')
  mkdirSync(config, { recursive: true })
  writeFileSync(
    join(config, 'config'),
    'Host desk\n  User alice\n  IdentityFile ~/.ssh/desk\n  Port 2202\nHost travel\n  User guest\n',
  )
  const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
  await guard(local, app, 'gateway-ssh-alias', async () => {
    await open(app)
    await app.click('.s-mode-card[data-mode=ssh]')
    await field(app, 'label', 'Portable')
    const choose = async (host: string) => {
      const trigger = "document.querySelector('.gateway-editor [role=combobox]')"
      await app.waitFor('!!' + trigger, 'the host selector')
      await app.eval(trigger + '.focus()')
      await app.press('Enter')
      const option =
        "[...document.querySelectorAll('[role=option]')].find(o=>o.innerText.trim()===" +
        JSON.stringify(host) +
        ')'
      await app.waitFor('!!(' + option + ')', host)
      await app.eval('(' + option + ').focus()')
      await app.press('Enter')
    }
    await choose('desk')
    await app.waitFor(fieldValue('user') + "==='alice'", 'user from SSH config')
    expect(await app.eval(fieldValue('port'))).toBe('2202')
    expect(await app.eval(fieldValue('keyPath'))).toBe('~/.ssh/desk')
    await field(app, 'remoteHermesPath', '/bin/desktop-hermes')
    await field(app, 'remoteProfile', 'desk')
    await choose('travel')
    await app.waitFor(fieldValue('user') + "==='guest'", 'new host defaults')
    for (const key of ['port', 'keyPath', 'remoteHermesPath', 'remoteProfile']) {
      expect(await app.eval(fieldValue(key))).toBe('')
    }
    await field(app, 'port', '82413')
    await app.waitFor("!!document.querySelector('.gateway-feedback[role=alert]')", 'invalid port')
    await field(app, 'port', '2234')
    await field(app, 'user', 'bob')
    await click(app, '.s-mode-save', 'Save connection')
    await app.waitFor("!!document.querySelector('[data-gateway=portable]')", 'saved SSH host')
    await click(app, '[data-gateway=portable]', 'Edit')
    await app.waitFor(fieldValue('user') + "==='bob'", 'saved user override')
    expect(await app.eval(fieldValue('port'))).toBe('2234')
    expect(await app.eval(fieldValue('keyPath'))).toBe('')
  })
}, 120_000)

test('agent overview: a remote routine cannot follow a same-name profile to another machine', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([])
  worlds.push(remote)
  const endpoint = launchGateway(remote)
  for (const w of [local, remote]) {
    const home = join(w.home, 'profiles', 'work')
    mkdirSync(join(home, 'cron'), { recursive: true })
    if (w === local) copyFileSync(join(w.home, 'config.yaml'), join(home, 'config.yaml'))
    const job = {
      id: 'invoices',
      name: w === local ? 'Device invoices' : 'Lab invoices',
      prompt: w === local ? 'Check the private records' : 'Check the lab records',
      enabled: false,
      state: 'paused',
      schedule: { kind: 'cron', expr: '0 9 * * 1', display: '0 9 * * 1' },
      deliver: 'inbox',
    }
    writeFileSync(join(home, 'cron/jobs.json'), JSON.stringify({ jobs: [job] }))
  }
  useLab(local, endpoint)
  const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
  await guard(local, app, 'agent-overview-remote', async () => {
    await app.eval('location.hash = "#/profiles"')
    const work = `[...document.querySelectorAll('.agent-directory-card')].find(el => el.getAttribute('aria-label').toLowerCase().startsWith('work'))`
    await app.waitFor(`!!(${work})`, 'the remote work agent')
    await app.eval(`(${work}).click()`)
    await app.waitFor(
      "document.querySelector('[data-agent-link=routines]')?.textContent.includes('1 routine')",
      'one routine for the remote agent',
    )
    await app.click('[data-agent-link=routines]')
    await app.waitFor(
      "document.querySelector('[data-agent-job=invoices]')?.innerText.includes('Lab invoices')",
      'the remote schedule',
    )
    await app.click('[data-agent-job=invoices]')
    await app.waitFor(
      "document.querySelector('.routines-prompt')?.innerText.includes('lab records')",
      'the remote transcript owner',
    )
    expect(await app.eval<string>('location.hash')).toContain('connection=lab')
    expect(await app.eval<string>('location.hash')).toContain('profile=work')
    await app.eval('location.hash="#/settings?agentProfile=work&connection=lab&tab=routines"')
    await app.waitFor("!!document.querySelector('[data-agent-link=new-routine]')", 'the remote creation link')
    await app.click('[data-agent-link=new-routine]')
    await app.waitFor(
      "document.querySelector('.cron-form .routines-agent select')?.value==='work'",
      'the selected agent in the new routine draft',
    )
    await app.press('Escape')
    await app.waitFor("!document.querySelector('.cron-form')", 'dismiss the unsent draft')
    for (const route of [
      'cron?profile=work&job=invoices',
      'settings?agentProfile=work',
      'inbox?profile=work',
    ]) {
      await app.eval(`location.hash = '#/${route}&connection=local'`)
      await app.waitFor(
        "document.querySelector('.s-scope-error[role=alert]')?.textContent.includes('another machine')",
        'a stale local link is refused',
      )
      expect(
        await app.eval("!!document.querySelector('.routines-card, [data-agent-link=routines], .inbox-page')"),
      ).toBe(false)
    }
    expect(local.requests()).toHaveLength(0)
    expect(remote.requests()).toHaveLength(0)
  })
}, 120000)

test('portal: SSH terminal starts in the remote project and retires on a gateway switch', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([])
  worlds.push(remote)
  const folder = createProject(remote, "Lab's notes")
  const login = script(
    join(local.dir, 'login'),
    `echo $$ > "${local.dir}/shell.pid"
echo simulated-login
exec /bin/sh -i`,
  )
  // The only SSH executable used here lives in this test's private home. The forward is
  // a local TCP proxy. A real PTY runs the client's quoted cd against the other test home.
  const fixture = join(import.meta.dir, '../../../tests/e2e/fixture/ssh')
  const ssh = script(
    join(local.dir, 'ssh'),
    `case " $* " in
  *" -tt "*)
    test -z "$HERMES_HOME$OPENAI_API_KEY$HERMES_DESKTOP_HERMES" || exit 7
    test "$PWD" = "${local.dir}" || exit 8
    while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do shift; done
    test "$2" = box.invalid || exit 9
    export SHELL="${login}"
    exec /bin/sh -c "$3" ;;
  *" -L "*)
    export STANDIN_DIR="${local.dir}"
    exec "${fixture}" "$@" ;;
  *" gateway attach "*)
    export HOME="${remote.dir}" HERMES_HOME="${remote.home}"
    exec "${HERMES}" gateway attach --start --json ;;
  *) exit 10 ;;
esac`,
  )
  const config = join(local.home, 'config.yaml')
  writeFileSync(config, readFileSync(config, 'utf8') + 'desktop:\n  ssh_path: ' + JSON.stringify(ssh) + '\n')
  writeFileSync(
    join(local.home, 'gateway-connections.json'),
    JSON.stringify({
      version: 2,
      primary: 'box',
      connections: [
        { id: 'local', kind: 'local', label: 'This device' },
        { id: 'box', kind: 'ssh', label: 'Box', host: 'alice@box.invalid' },
      ],
    }),
  )
  const app = await local.launch({
    env: {
      HOME: local.dir,
      USERPROFILE: local.dir,
      PATH: local.dir + ':' + process.env['PATH'],
      OPENAI_API_KEY: 'synthetic-key',
    },
  })
  await guard(local, app, 'gateway-ssh-terminal', async () => {
    await app.waitFor("!!document.querySelector('[data-status-item=workspace-cwd] button')", 'SSH workspace')
    await chooseProject(app, "Lab's notes")
    await app.waitFor(
      "document.querySelector('[data-status-item=workspace-cwd] button')?.title===" + JSON.stringify(folder),
      'remote draft project',
    )
    const generation = await app.eval<number>(
      "window.hermes.invoke('connections.list').then(view=>view.generation)",
    )
    const owner = { gateway: 'box', generation, profile: 'default', ssh: true }
    const start = (request: unknown) =>
      app.eval(
        `window.hermes.invoke('terminal.start', ${JSON.stringify({ owner: request, cwd: folder, cols: 80, rows: 24 })}).then(value=>value.ok)`,
      )
    expect(await start({ ...owner, profile: 'missing' })).toBe(false)
    expect(await start({ ...owner, generation: generation + 1 })).toBe(false)
    expect(await start({ ...owner, ssh: false })).toBe(false)
    expect(await start(undefined)).toBe(false)
    expect(existsSync(join(local.dir, 'shell.pid'))).toBe(false)
    await app.click('button[aria-label="Show right sidebar"]')
    const opener = '.workspace-panel button[aria-label="Terminal · SSH · box"]'
    await app.waitFor(`!!document.querySelector('${opener}')`, 'SSH terminal action')
    await app.click(opener)
    await app.waitFor(
      "document.querySelector('.xterm-rows')?.textContent.includes('simulated-login')",
      'SSH login',
    )
    expect(await app.text('.workspace-terminal-host')).toBe('SSH · box')
    const pid = Number(readFileSync(join(local.dir, 'shell.pid'), 'utf8'))
    expect(alive(pid)).toBe(true)
    await app.type('cat marker.txt')
    await app.press('Enter')
    await app.waitFor(
      `document.querySelector('.xterm-rows')?.textContent.includes("Lab's notes file contents")`,
      'remote relative command',
    )
    await open(app)
    await click(app, '[data-gateway=box]', 'Remove')
    await click(app, '.app-dialog', 'Remove')
    await app.waitFor(
      "!!document.querySelector('[data-composer-input]') && location.hash==='#/'",
      'local workspace',
    )
    expect(await eventually(() => !alive(pid), 5000)).toBe(true)
    expect(await start(owner)).toBe(false)
    expect(await app.eval("!!document.querySelector('.workspace-terminal')")).toBe(false)
    expect(local.requests()).toHaveLength(0)
    expect(remote.requests()).toHaveLength(0)
  })
}, 120_000)

test('portal: Managed updates updates an SSH host and shows the versions and the profile it restored', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([])
  worlds.push(remote)
  // The host's real gateway, through the user's ssh. Every other command runs on this machine's
  // shell as the host's would, where `hermes` (on the host's PATH) plays the update: the real one
  // would move this checkout. It records the run, waits for the test, and moves the version.
  const fixture = join(import.meta.dir, '../../../tests/e2e/fixture/ssh')
  const version = join(local.dir, 'host-version')
  writeFileSync(version, 'v1.0.0')
  const bin = join(local.dir, 'host-bin')
  mkdirSync(bin)
  script(
    join(bin, 'hermes'),
    `case " $* " in
  *" --version "*)
    echo "Hermes Agent $(cat "${version}") (2026.12.1)" ;;
  *" update --yes "*)
    echo run >> "${local.dir}/updates"
    # Held until the test has seen the run in flight.
    while [ ! -e "${local.dir}/release" ]; do sleep 0.05; done
    echo v1.1.0 > "${version}"
    echo "✓ Updated" ;;
  *) exit 10 ;;
esac`,
  )
  const ssh = script(
    join(local.dir, 'ssh'),
    `case " $* " in
  *" -L "*)
    export STANDIN_DIR="${local.dir}"
    exec "${fixture}" "$@" ;;
  *" gateway attach "*)
    export HOME="${remote.dir}" HERMES_HOME="${remote.home}"
    exec "${HERMES}" gateway attach --start --json ;;
  *)
    while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do shift; done
    shift
    export PATH="${bin}:$PATH" TMPDIR="${local.dir}"
    exec /bin/sh -c "$*" ;;
esac`,
  )
  const config = join(local.home, 'config.yaml')
  writeFileSync(config, readFileSync(config, 'utf8') + 'desktop:\n  ssh_path: ' + JSON.stringify(ssh) + '\n')
  writeFileSync(
    join(local.home, 'gateway-connections.json'),
    JSON.stringify({
      version: 2,
      primary: 'box',
      connections: [
        { id: 'local', kind: 'local', label: 'This device' },
        { id: 'box', kind: 'ssh', label: 'Box', host: 'alice@box.invalid' },
      ],
    }),
  )
  const app = await local.launch({
    env: { HOME: local.dir, USERPROFILE: local.dir, PATH: local.dir + ':' + process.env['PATH'] },
  })
  await guard(local, app, 'gateway-managed-update', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'the SSH host attached')
    await app.eval('location.hash = "#/settings?tab=gateway&page=managed-updates"')
    const row = '.s-managed-update[data-connection=box]'
    await app.waitFor(
      `document.querySelector('${row}')?.innerText.includes('alice@box.invalid')`,
      'the SSH host row',
    )
    expect(await app.eval<string>("document.querySelector('.s-section-head h3').innerText")).toBe(
      'Managed updates',
    )
    await app.eval(`document.querySelector('${row} .s-button').click()`)
    await app.waitFor(`document.querySelector('${row}')?.dataset.status === 'updating'`, 'updating')
    expect(await app.eval<boolean>(`document.querySelector('${row} .s-button').disabled`)).toBe(true)
    writeFileSync(join(local.dir, 'release'), '')
    await app.waitFor(`document.querySelector('${row}')?.dataset.status === 'updated'`, 'updated', 60_000)
    const text = await app.eval<string>(`document.querySelector('${row}').innerText`)
    expect(text).toContain('Updated')
    expect(text).toContain('v1.0.0 → v1.1.0')
    expect(text).toContain('Restored agents: default')
    expect(readFileSync(join(local.dir, 'updates'), 'utf8').trim().split('\n')).toEqual(['run'])
    // The chat is served again after the update.
    await app.eval('location.hash = "#/"')
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'the composer back')
    expect(local.requests()).toHaveLength(0)
  })
}, 120_000)

test('portal: choose projects on a remote gateway before first send and between turns', async () => {
  const local = await World.create([])
  worlds.push(local)
  const read = { tool_calls: [{ name: 'terminal', arguments: { command: 'cat marker.txt' } }] }
  const remote = await World.create([read, { text: 'Read first.' }, read, { text: 'Read second.' }], {
    aux: 'Remote project',
  })
  worlds.push(remote)
  createProject(local, 'Device')
  const first = createProject(remote, 'Design')
  const second = createProject(remote, 'Research')
  useLab(local, launchGateway(remote))
  const env = { HOME: local.dir, USERPROFILE: local.dir }
  const app = await local.launch({ env })
  const chip = 'document.querySelector(\'[data-status-item="workspace-cwd"] button\')?.title'
  await guard(local, app, 'gateway-project-choice', async () => {
    await app.waitFor(chip + "==='Home'", 'remote home')
    await chooseProject(app, 'Design')
    await app.waitFor(chip + '===' + JSON.stringify(first), 'selected remote folder')
    if (!app.process) throw new Error('Missing Electron process')
    const exited = once(app.process, 'exit')
    await app.eval("window.hermes.send('app.quit')")
    expect((await exited)[0]).toBe(0)
  })
  const again = await local.launch({ env })
  await guard(local, again, 'gateway-project-after-restart', async () => {
    await again.waitFor(chip + '===' + JSON.stringify(first), 'draft folder restored')
    await sendPrompt(again, 'Read the first marker.')
    await again.waitFor(
      "document.body.innerText.includes('Read first.') && !document.querySelector('[aria-label=Stop]')",
      'first folder',
    )
    const route = await again.eval<string>('location.hash')
    expect(route).toContain('connection=lab')
    await chooseProject(again, 'Research')
    await again.waitFor(chip + '===' + JSON.stringify(second), 'second remote folder')
    await sendPrompt(again, 'Read the next marker.')
    await again.waitFor(
      "document.body.innerText.includes('Read second.') && !document.querySelector('[aria-label=Stop]')",
      'second folder',
    )
    expect(await again.eval<string>('location.hash')).toBe(route)
    const requests = JSON.stringify(remote.requests())
    expect(requests).toContain('Design file contents')
    expect(requests).toContain('Research file contents')
    expect(requests).not.toContain(local.dir)
    expect(local.requests()).toHaveLength(0)
    await again.click('button[aria-label="Show right sidebar"]')
    await again.waitFor(
      '!!document.querySelector(\'.workspace-remote button[title="marker.txt"]\')',
      'remote file list',
    )
    await again.click('.workspace-remote button[title="marker.txt"]')
    await again.waitFor(
      "document.querySelector('.workspace-preview pre')?.textContent==='Research file contents'",
      'current project preview',
    )
  })
}, 120_000)

test('portal: browse and create a working folder on the gateway without a local dialog', async () => {
  const local = await World.create([])
  worlds.push(local)
  const read = { tool_calls: [{ name: 'terminal', arguments: { command: 'cat marker.txt' } }] }
  const remote = await World.create([read, { text: 'Gateway marker read.' }], { aux: 'Folder test' })
  worlds.push(remote)
  const root = join(remote.dir, 'Project files')
  const created = join(root, 'New notes')
  mkdirSync(root)
  mkdirSync(join(root, 'Existing'))
  mkdirSync(join(local.dir, 'Device only'))
  symlinkSync(join(local.dir, 'Device only'), join(remote.dir, 'Private alias'))
  useLab(local, launchGateway(remote))
  const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
  const chip = 'document.querySelector(\'[data-status-item="workspace-cwd"] button\')?.title'
  const path = "document.querySelector('.remote-picker header > span')?.title"
  const picker = '.remote-picker'
  const entries = '.remote-picker-entries'
  const input = picker + ' input'
  await guard(local, app, 'gateway-folder-picker', async () => {
    await app.waitFor(chip + "==='Home'", 'remote draft')
    await chooseProject(app, 'Choose remote folder')
    await app.waitFor(path + '===' + JSON.stringify(remote.dir), 'gateway home')
    expect(await app.text(entries)).not.toContain('Device only')
    expect(await app.text(entries)).not.toContain('Private alias')
    await click(app, entries, 'Project files')
    await app.waitFor(path + '===' + JSON.stringify(root), 'remote parent')
    await click(app, picker, 'New folder')
    await app.waitFor(`document.activeElement.matches('${input}')`, 'focus name')
    await app.type('Abandoned')
    await app.press('Escape')
    await app.waitFor(
      `!document.querySelector('${input}') && ${path}===${JSON.stringify(root)}`,
      'cancel name only',
    )
    expect(existsSync(join(root, 'Abandoned'))).toBe(false)
    await click(app, picker, 'New folder')
    await app.waitFor(`document.activeElement.matches('${input}')`, 'name a new folder')
    await app.type('Existing')
    await app.press('Enter')
    await app.waitFor(
      "document.querySelector('.remote-picker [role=alert]')?.innerText.includes('already taken')",
      'duplicate refused',
    )
    expect(await app.eval(`document.querySelector('${input}').value`)).toBe('Existing')
    await app.eval(`document.querySelector('${input}').select()`)
    await app.type('New notes')
    await app.press('Enter')
    await app.waitFor(path + '===' + JSON.stringify(created), 'new remote directory')
    expect(existsSync(created)).toBe(true)
    expect(existsSync(join(local.dir, 'Project files', 'New notes'))).toBe(false)
    const inside = await app.eval<boolean>(`(() => {
      const dialog = document.querySelector('.app-dialog').getBoundingClientRect()
      return [...document.querySelectorAll('.remote-picker button, .remote-picker-entries')].every(el => {
        const bounds = el.getBoundingClientRect()
        return bounds.left >= dialog.left && bounds.right <= dialog.right
      })
    })()`)
    expect(inside).toBe(true)
    await app.screenshot(join(local.dir, 'gateway-folder-picker.png'))
    await click(app, picker, 'Select folder')
    await app.waitFor(chip + '===' + JSON.stringify(created), 'draft folder selected')
    writeFileSync(join(created, 'marker.txt'), 'gateway notes marker')
    await sendPrompt(app, 'Read the working directory marker.')
    await app.waitFor(
      "document.body.innerText.includes('Gateway marker read.') && !document.querySelector('[aria-label=Stop]')",
      'remote tool read',
    )
    expect(JSON.stringify(remote.requests())).toContain('gateway notes marker')
    const route = await app.eval<string>('location.hash')
    await chooseProject(app, 'Choose remote folder')
    await app.waitFor(path + '===' + JSON.stringify(created), 'session working directory')
    await app.click('.remote-picker button:has(.codicon-arrow-up)')
    await app.waitFor(path + '===' + JSON.stringify(root), 'navigate up')
    await app.press('Escape')
    await app.waitFor("!document.querySelector('.remote-picker')", 'closed without selecting')
    expect(await app.eval(chip)).toBe(created)
    expect(await app.eval<string>('location.hash')).toBe(route)
    expect(local.requests()).toHaveLength(0)
  })
}, 120_000)

test('portal: a remote agent Screen uses its own profile and closes when the chat changes', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([], { aux: 'Work on remote' })
  worlds.push(remote)
  useLab(local, launchGateway(remote))
  const config = join(remote.home, 'profiles', 'work', 'config.yaml')
  writeFileSync(
    config,
    readFileSync(config, 'utf8') + '\nbot_desktop:\n  geometry: 640x480\n  min_free_memory_mb: 0\n',
  )
  const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
  const work = '.portal-agent-group[aria-label^=Work]'
  const menu = work + ' .portal-agent-menu-trigger'
  const show = async () => {
    await app.waitFor(`!!document.querySelector('${menu}')`, 'remote agent menu')
    await app.eval(`document.querySelector('${menu}').focus()`)
    await app.press('Enter')
    const item =
      "[...document.querySelectorAll('[role=menuitem]')].find(el=>el.innerText.trim()==='Open Screen')"
    await app.waitFor(`!!(${item})`, 'remote Screen action')
    await app.eval(`(${item}).click()`)
    await app.waitFor(
      "document.querySelector('.screen-panel')?.innerText.includes('Screen is off')",
      'private Screen stopped',
    )
  }
  await guard(local, app, 'remote-agent-screen', async () => {
    await show()
    const startup = '.screen-startup [role=switch]'
    await app.waitFor(
      `document.querySelector('${startup}')?.ariaChecked==='false'`,
      'automatic start defaults off',
    )
    expect(await app.text('.screen-startup')).toContain('Lab')
    await app.click(startup)
    await app.waitFor(
      `document.querySelector('${startup}:enabled')?.ariaChecked==='true'`,
      'saved automatic start',
    )
    expect(readFileSync(config, 'utf8')).toContain('auto_start: true')
    expect(readFileSync(join(remote.home, 'config.yaml'), 'utf8')).not.toContain('auto_start: true')
    expect(readFileSync(join(local.home, 'config.yaml'), 'utf8')).not.toContain('auto_start: true')
    await app.screenshot(join(local.dir, 'remote-screen-startup.png'))
    const saved = readFileSync(config, 'utf8')
    writeFileSync(config, saved.replace('min_free_memory_mb: 0', 'min_free_memory_mb: 999999999'))
    const start = "document.querySelector('.screen-panel .workspace-empty button')"
    await app.waitFor(
      `${start}?.disabled && document.querySelector('.screen-panel')?.innerText.includes('999999999 MB')`,
      'low memory disables Start and explains the remote resource requirement',
    )
    await app.screenshot(join(local.dir, 'remote-screen-blocked.png'))
    writeFileSync(config, saved)
    await app.waitFor(`${start}?.disabled===false`, 'free memory allows Start again')
    await app.click('.screen-panel .workspace-empty button')
    await app.waitFor(
      "document.querySelector('.screen-stage img')?.naturalWidth===640 && document.querySelector('.screen-stage img').naturalHeight===480",
      'remote work geometry',
    )
    const row = work + ' .portal-agent-screen'
    await app.waitFor(`!!document.querySelector('${row}')`, 'remote Screen under its owner')
    expect(await app.eval("document.querySelectorAll('.portal-agent-screen').length")).toBe(1)
    await app.click(row + ' button[aria-haspopup=dialog]')
    await app.waitFor(
      "document.querySelector('.portal-screen-preview img')?.naturalWidth===320",
      'remote thumbnail on request',
    )
    await app.click('.portal-screen-preview button')
    await app.waitFor("!document.querySelector('.portal-screen-preview')", 'return to the live viewer')
    await app.click('.screen-toolbar button:first-child')
    await app.waitFor(
      "document.querySelector('.screen-panel')?.innerText.includes('Hand back')",
      'remote control',
    )
    await app.screenshot(join(local.dir, 'remote-agent-screen.png'))
    await app.click(work + ' .portal-agent-new')
    await app.waitFor("!document.querySelector('.screen-panel')", 'private viewer detached on chat change')
    await app.waitFor(`!document.querySelector('${row}')`, 'remote Screen row removed after detach')
    await show()
    expect(existsSync(join(local.home, 'profiles', 'work'))).toBe(false)
  })
}, 120_000)

test('portal: switching away from a remote gateway fences a draft that failed to save', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([])
  worlds.push(remote)
  useLab(local, launchGateway(remote))
  const app = await local.launch()
  await guard(local, app, 'remote-unsaved-exit', async () => {
    await unsavedChat(app, 'Only for the old gateway')
    await app.eval("void window.hermes.invoke('connections.select',{id:'local'})")
    await app.waitFor(
      "document.querySelector('.app-dialog')?.textContent.includes('Only for the old gateway') && !document.querySelector('[data-composer-input]')",
      'only the previous draft review remains',
      5000,
    )
    expect(await app.text('.app-dialog')).not.toContain('Keep editing')
    await app.eval('window.storageFull=false')
    await draftDecision(app, 'Save all')
    await app.waitFor(
      "document.querySelector('[data-composer-input]')?.innerText.trim()===''",
      'the new gateway has no foreign draft',
    )
    expect(await app.eval("window.hermes.invoke('connections.list')")).toMatchObject({ active: 'local' })
    await app.eval("void window.hermes.invoke('connections.select',{id:'lab'})")
    await app.waitFor(
      "document.querySelector('[data-composer-input]')?.innerText.trim()==='Only for the old gateway'",
      'the saved draft returns on the original gateway',
    )
    expect(local.requests()).toHaveLength(0)
    expect(remote.requests()).toHaveLength(0)
  })
})

test('portal: a large download saves original profile bytes and cancels partial replacements', async () => {
  const local = await World.create([])
  worlds.push(local)
  const name = 'report.bin'
  const remote = await World.create(dir => [
    { text: 'Report ready.\nMEDIA:' + join(dir, 'home', 'profiles', 'work', 'outputs', name) },
  ])
  worlds.push(remote)
  useLab(local, launchGateway(remote))
  const folder = join(remote.home, 'profiles', 'work', 'outputs')
  mkdirSync(folder, { recursive: true })
  const source = join(folder, name)
  const original = Buffer.alloc(16 * 1024 * 1024 + 37, 37)
  writeFileSync(source, original)
  const app = await local.launch({ entry: join(import.meta.dir, 'fixture', 'session-picker.mjs') })
  await guard(local, app, 'large-download', async () => {
    const target = join(local.userData, name)
    const held = () =>
      readdirSync(local.userData).some(file => file.startsWith('.hermes-') && file.endsWith('.tmp'))
    writeFileSync(target, 'keep me')
    const work = '.portal-agent-group[aria-label^=Work] .portal-agent-new'
    await app.waitFor(`!!document.querySelector('${work}')`, 'the remote profile')
    await app.click(work)
    await sendPrompt(app, 'Make the report')
    const download = '.inline-delivery button:has(.codicon-desktop-download)'
    await app.waitFor(`!!document.querySelector('${download}')`, 'download action')
    await app.eval(`(() => {
      const send=WebSocket.prototype.send
      window.hold=true
      window.offsets=[]
      WebSocket.prototype.send=function(raw){
        const frame=JSON.parse(raw)
        if(frame.method==='sessions.download_artifact'){
          window.offsets.push(frame.params.offset)
          if(frame.params.offset>0 && window.hold){
            window.resume=()=>send.call(this,raw)
            return
          }
        }
        return send.call(this,raw)
      }
    })()`)
    await app.click(download)
    await app.waitFor('!!window.resume', 'first block staged before requesting more', 5000)
    expect(held()).toBe(true)
    expect(readFileSync(target, 'utf8')).toBe('keep me')
    appendFileSync(source, 'change the version')
    await app.eval('window.hold=false; window.resume(); window.resume=null')
    await app.waitFor('document.body.innerText.includes("Download failed")', 'stale source refused')
    expect(held()).toBe(false)
    expect(readFileSync(target, 'utf8')).toBe('keep me')
    writeFileSync(source, original)
    await app.eval('window.offsets=[]')
    await app.click(download)
    expect(await eventually(() => statSync(target).size === original.length, 15000)).toBe(true)
    expect(readFileSync(target).equals(original)).toBe(true)
    expect(await app.eval('window.offsets')).toEqual(Array.from({ length: 17 }, (_, i) => i * 1024 * 1024))
    await app.eval('window.hold=true')
    await app.click(download)
    await app.waitFor('!!window.resume', 'another transfer pending')
    expect(held()).toBe(true)
    await app.eval("void window.hermes.invoke('connections.select',{id:'local'})")
    expect(await eventually(() => !held(), 5000)).toBe(true)
    expect(readFileSync(target).equals(original)).toBe(true)
    await localReady(app, local)
    expect(local.requests()).toHaveLength(0)
  })
}, 120000)

test('portal: remote draft attachment preview drops both images when the gateway disconnects', async () => {
  const local = await World.create([])
  worlds.push(local)
  const remote = await World.create([])
  worlds.push(remote)
  const endpoint = launchGateway(remote)
  const proxy = await accessProxy(endpoint.http_origin)
  try {
    useLab(local, endpoint, proxy.url)
    const app = await local.launch()
    await guard(local, app, 'gateway-draft-preview', async () => {
      const photo = join(local.dir, 'tile.png')
      const bytes = readFileSync(join(import.meta.dir, '../../../../../tests/differential/fixtures/red.png'))
      writeFileSync(photo, bytes)
      await dropFile(app, photo)
      writeFileSync(photo, 'device replacement')
      const thumb = 'document.querySelector(".composer-attachment-tile img")'
      await app.waitFor(thumb + '?.naturalWidth > 0', 'gateway thumbnail')
      await app.click('button.composer-attachment-tile')
      const full = 'document.querySelector(".composer-attachment-preview img")'
      const staged = full + `?.src === 'data:image/png;base64,${bytes.toString('base64')}'`
      await app.waitFor(staged, 'original staged photo on remote gateway')
      proxy.drop()
      await app.waitFor(
        `!!document.querySelector('.composer-attachment-preview [role=alert]') && !${full} && !${thumb}`,
        'no remote bytes after disconnect',
        5000,
      )
      proxy.resume()
      await app.waitFor(staged, 'gateway photo after reconnect')
      await app.press('Escape')
      await app.waitFor(thumb + '?.naturalWidth > 0', 'thumbnail after reconnect')
      await app.click('.composer-attachment-remove')
      await app.waitFor('!document.querySelector(".composer-attachment")', 'removed draft receipt')
      expect(remote.requests()).toHaveLength(0)
      expect(local.requests()).toHaveLength(0)
    })
  } finally {
    proxy.close()
  }
}, 120_000)

test('portal: blank chat uses the current remote machine and its own saved default', async () => {
  const local = await World.create([])
  const remote = await World.create([{ text: 'Only the Lab agent answers.' }])
  worlds.push(local, remote)
  useLab(local, launchGateway(remote))
  writeFileSync(join(remote.home, 'active_profile'), 'work\n')
  writeFileSync(join(remote.home, 'profiles', 'work', 'profile.yaml'), 'display_name: Lab Analyst\n')
  const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
  await guard(local, app, 'remote-blank-chat', async () => {
    const target = "document.querySelector('.portal-new-session-picker')"
    await app.waitFor(
      `${target}?.getAttribute('aria-label').endsWith(' · Lab')`,
      'current machine in the picker',
    )
    await app.eval(`${target}.focus()`)
    await app.press('Enter')
    const blank =
      "[...document.querySelectorAll('.new-chat-option')].find(item=>item.innerText.includes('Start blank chat'))"
    await app.waitFor(`!!(${blank})`, 'blank chat option')
    expect(
      await app.eval(
        "document.querySelector('[role=option][aria-label^=\"Lab Analyst\"]')?.getAttribute('aria-label')",
      ),
    ).toBe('Lab Analyst · Lab')
    await app.eval(`(${blank}).focus()`)
    await app.press('Enter')
    await app.waitFor(
      `${target}?.getAttribute('aria-label').endsWith('Lab Analyst · Lab')`,
      'remote work agent selected',
    )
    await sendPrompt(app, 'Check our lab')
    await app.waitFor(
      "location.hash.includes('profile=work') && document.body.innerText.includes('Only the Lab agent answers.')",
      'Lab work agent response',
    )
    expect(local.requests()).toHaveLength(0)
  })
}, 120_000)

test('portal: saved remote agent stays with its gateway and removal clears its startup choice', async () => {
  const local = await World.create([])
  const remote = await World.create([])
  worlds.push(local, remote)
  useLab(local, launchGateway(remote))
  mkdirSync(local.userData, { recursive: true })
  const path = join(local.userData, 'active-profile.json')
  const previous = {
    profile: 'default',
    defaultRoute: { connectionId: 'lab', profile: 'work' },
    connectionProfiles: { lab: 'work', other: 'work' },
    kept: true,
  }
  writeFileSync(path, JSON.stringify(previous))
  const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
  await guard(local, app, 'removed-gateway-agent', async () => {
    await app.waitFor(
      "!!document.querySelector('.portal-agent-group[aria-label^=Work] .portal-chat-row-draft')",
      'remote startup owner',
    )
    expect(JSON.parse(readFileSync(path, 'utf8'))).toEqual(previous)
    await open(app)
    await click(app, '[data-gateway=lab]', 'Remove')
    await click(app, '.app-dialog', 'Remove')
    await app.waitFor(
      "!!document.querySelector('.portal-agent-group[aria-label^=Hermes] .portal-chat-row-draft')",
      'local owner after removal',
    )
    expect(JSON.parse(readFileSync(path, 'utf8'))).toEqual({
      ...previous,
      defaultRoute: null,
      connectionProfiles: { other: 'work' },
    })
  })
}, 120_000)

test('portal: startup repair refuses to move a tested token onto a replacement gateway', async () => {
  const local = await World.create([])
  const remote = await World.create([])
  worlds.push(local, remote)
  const endpoint = launchGateway(remote)
  let replace: (() => void) | null = null
  const proxy = await accessProxy(endpoint.http_origin, () => replace?.())
  try {
    useLab(local, { ...endpoint, token: 'expired' }, proxy.url)
    const file = join(local.home, 'gateway-connections.json')
    const app = await local.launch({ env: { HOME: local.dir, USERPROFILE: local.dir } })
    await guard(local, app, 'repair-changed', async () => {
      const input = '.boot-failure input[type=password]'
      await app.waitFor(`!!document.querySelector('${input}')`, 'credential repair')
      await app.eval(`document.querySelector('${input}').focus()`)
      await app.type(endpoint.token)
      await app.waitFor(`document.querySelector('${input}').value.length>0`, 'a replacement token')
      // Another process edits this same ID as the original server receives
      // the connection test. The write lock must see that newer identity.
      const generation = await app.eval<number>(
        "window.hermes.invoke('connections.list').then(view => view.generation)",
      )
      let replaced = false
      replace = () => {
        replace = null
        const before = readFileSync(file, 'utf8')
        writeFileSync(
          file,
          before.replace(proxy.url, proxy.url + '/replacement').replace('expired', 'replacement-only'),
        )
        replaced = true
      }
      await click(app, '.boot-failure', 'Save and reconnect')
      await until(() => replaced || null, 5000, 'the external edit')
      await app.waitFor(
        `!!document.querySelector('.boot-refused') || window.hermes.invoke('connections.list').then(view => view.generation!==${generation})`,
        'refusal or a changed gateway',
      )
      const saved = readFileSync(file, 'utf8')
      expect(saved.includes(proxy.url + '/replacement')).toBe(true)
      expect(saved.includes('replacement-only')).toBe(true)
      expect(saved.includes(endpoint.token)).toBe(false)
      await app.waitFor(
        `window.hermes.invoke('connections.list').then(view => view.generation!==${generation})`,
        'gateway replacement observed',
      )
      await app.waitFor(
        `document.querySelector('${input}')?.value===''`,
        'the replacement has an empty credential field',
      )
      const tested = await app.eval(
        `window.hermes.invoke('connections.test',{draft:{kind:'remote',id:'lab',label:'Lab',token:'stale-test-only',repairGeneration:${generation}}})`,
      )
      expect(tested).toMatchObject({
        ok: false,
        failure: { message: 'The active gateway changed. Check the connection and enter the token again.' },
      })
      expect(readFileSync(file, 'utf8') === saved).toBe(true)
      expect(remote.requests()).toHaveLength(0)
    })
  } finally {
    proxy.close()
  }
}, 120_000)

const firstRunRemote = (local: World) =>
  local.launch({
    env: {
      HOME: local.dir,
      USERPROFILE: local.dir,
      HERMES_DESKTOP_HERMES: '',
      HERMES_DESKTOP_IGNORE_EXISTING: '1',
      HERMES_DESKTOP_INSTALLER: join(import.meta.dir, 'fixture', 'install.sh'),
    },
  })

test('portal: first-run remote setup requires a test for the current address and token', async () => {
  const local = await World.create([])
  const remote = await World.create([{ text: 'Remote setup complete.' }])
  worlds.push(local, remote)
  const endpoint = launchGateway(remote)
  const app = await firstRunRemote(local)
  await guard(local, app, 'first-remote', async () => {
    await app.waitFor("!!document.querySelector('.boot-choice-card')", 'first-run choices')
    await app.click('.boot-choice-card')
    const url = '.boot-remote input:not([type=password])'
    const token = '.boot-remote input[type=password]'
    const disabled = "document.querySelector('.boot-remote-actions button:last-child')?.disabled"
    await app.waitFor(`!!document.querySelector('${url}')`, 'gateway address')
    const type = async (selector: string, value: string) => {
      await app.eval(`document.querySelector('${selector}').select()`)
      await app.type(value)
    }
    await type(url, endpoint.http_origin)
    await app.waitFor(`!!document.querySelector('${token}')`, 'the local gateway takes a token')
    await type(token, endpoint.token)
    expect(await app.eval(disabled)).toBe(true)
    const testAndCheck = async () => {
      await click(app, '.boot-remote-actions', 'Test connection')
      await app.waitFor("!!document.querySelector('.boot-remote .boot-ok')", 'successful connection test')
      expect(await app.eval(disabled)).toBe(false)
      expect(await app.text('.boot-remote .boot-ok')).toBe('Connected to ' + endpoint.http_origin + '.')
    }
    await testAndCheck()
    await type(token, 'edited')
    expect(await app.eval(disabled)).toBe(true)
    await type(url, endpoint.http_origin + '/other')
    await type(url, endpoint.http_origin)
    await app.waitFor(`!!document.querySelector('${token}')`, 'the local gateway takes a token')
    expect(await app.eval(`document.querySelector('${token}').value`)).toBe('')
    await type(token, endpoint.token)
    await testAndCheck()
    await app.screenshot(join(local.dir, 'first-remote-tested.png'))
    await click(app, '.boot-remote-actions', 'Apply and reconnect')
    await sendPrompt(app, 'Which machine?')
    await app.waitFor("document.body.innerText.includes('Remote setup complete.')", 'new primary connected')
    expect(local.requests()).toHaveLength(0)
  })
}, 120_000)

test('portal: remote setup follows the latest public authentication result and tests the browser sign-in', async () => {
  const local = await World.create([])
  worlds.push(local)
  const waiting = Promise.withResolvers<Response>()
  const visible: string[] = []
  let provider = 'Example Lab'
  const status = (request: Request) => {
    const url = new URL(request.url)
    visible.push(
      [
        request.method,
        url.pathname,
        request.headers.has('authorization'),
        request.headers.has('cookie'),
      ].join(' '),
    )
    if (url.pathname === '/api/auth/providers')
      return Response.json({ providers: [{ name: 'example', display_name: provider }] })
    return Response.json({ auth_required: true, version: '1.4' })
  }
  let pending = false
  const slow = startOAuthStandin({
    status: () => {
      pending = true
      return waiting.promise
    },
  })
  const active = startOAuthStandin({ status })
  try {
    const app = await firstRunRemote(local)
    await guard(local, app, 'remote-auth', async () => {
      await app.waitFor("!!document.querySelector('.boot-choice-card')", 'first-run choices')
      await app.click('.boot-choice-card')
      const url = '.boot-remote input:not([type=password])'
      await app.waitFor(`!!document.querySelector('${url}')`, 'gateway address')
      await app.eval(`document.querySelector('${url}').select()`)
      await app.type(slow.url)
      await until(() => pending || null, 4000, 'first public lookup')
      await app.eval(`document.querySelector('${url}').select()`)
      await app.type(active.url)
      await app.waitFor(
        "document.querySelector('.boot-remote')?.innerText.includes('Sign in with Example Lab')",
        'browser sign-in',
      )
      waiting.resolve(Response.json({ auth_required: false }))
      await app.screenshot(join(local.dir, 'first-remote-auth.png'))
      expect(visible).toEqual(['GET /api/status false false', 'GET /api/auth/providers false false'])
      expect(active.live.size).toBe(0)
      expect(await app.eval("!!document.querySelector('.boot-remote input[type=password]')")).toBe(false)
      expect(
        await app.eval("document.querySelector('.boot-remote-actions button:last-child')?.disabled"),
      ).toBe(true)
      await click(app, '.boot-remote', 'Sign in with Example Lab')
      await app.waitFor(
        "document.querySelector('.boot-remote')?.innerText.includes('Browser sign-in completed.')",
        'signed in',
      )
      expect(active.live.size).toBe(1)
      await click(app, '.boot-remote-actions', 'Test connection')
      await app.waitFor(
        "document.querySelector('.boot-ok')?.innerText.startsWith('Connected to ')",
        'browser credential accepted',
      )
      expect(await app.text('.boot-ok')).toBe('Connected to ' + active.url + ' (1.4).')
      expect(
        await app.eval("document.querySelector('.boot-remote-actions button:last-child')?.disabled"),
      ).toBe(false)
      expect(await app.eval("window.hermes.invoke('connections.list')")).toMatchObject({ primary: 'local' })
      expect(slow.live.size).toBe(0)
      provider = 'W'.repeat(92)
      await app.eval(`document.querySelector('${url}').select()`)
      await app.type(active.url.replace('http://', ''))
      await app.waitFor(
        `document.querySelector('.boot-remote')?.innerText.includes('${provider}')`,
        'long provider name on scheme-less address',
      )
      await app.screenshot(join(local.dir, 'first-remote-long-provider.png'))
      expect(
        await app.eval(
          "document.querySelector('.boot-remote').scrollWidth<=document.querySelector('.boot-remote').clientWidth",
        ),
      ).toBe(true)
    })
  } finally {
    waiting.resolve(Response.json({ auth_required: false }))
    slow.stop()
    active.stop()
  }
}, 120_000)

/**
 * The saved settings of "Execution on this computer" (main/user-device/settings.ts) in `main`'s own
 * file, `user-device.json`, and the computer's facts (main/user-device/descriptor.ts) from a stand-in
 * host for each platform, as main's settings.ts and descriptor.test.ts read them; and the settings channels'
 * fix history (main df9a7845f9 a failed save changes nothing, 3c1a99bd87 and d1d88a4591 a removed connection
 * revokes every grant even when its save fails, d34562b0aa per agent and on by default, ipc.test.ts's cases).
 */

import { afterAll, expect, test } from 'bun:test'
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, win32 } from 'node:path'
import { type Caller, channels, userDeviceAgentKey, userDeviceDeclaration } from '@hermes/desktop-ipc'

import { type DescriptorHost, detectDeviceFacts, shellPath } from '../../main/user-device/descriptor.ts'
import { findOnPath, UserDevices } from '../../main/user-device/index.ts'
import { USER_DEVICE_SETTINGS_FILE, UserDeviceStore } from '../../main/user-device/settings.ts'

const root = mkdtempSync(join(process.env['DESKTOP_TEST_TMP'] ?? tmpdir(), 'user-device-'))
afterAll(() => rmSync(root, { recursive: true, force: true }))
let n = 0
const userData = (content?: string): string => {
  const dir = join(root, `u${(n += 1)}`)
  if (content !== undefined) {
    mkdirSync(dir, { recursive: true })
    writeFileSync(join(dir, USER_DEVICE_SETTINGS_FILE), content)
  }
  return dir
}
const saved = (dir: string): Record<string, unknown> =>
  JSON.parse(readFileSync(join(dir, USER_DEVICE_SETTINGS_FILE), 'utf8')) as Record<string, unknown>

test("main's file is read as main wrote it; Ask rows, bad keys and bad modes are not settings", async () => {
  const dir = join(root, 'main-file')
  const file = join(dir, USER_DEVICE_SETTINGS_FILE)
  await Bun.write(
    file,
    JSON.stringify({
      agents: {
        '["local","work"]': 'off',
        '["box","default"]': 'always',
        '["local","ask"]': 'ask',
        'not-a-key': 'off',
        '["local"]': 'off',
        '["local","bad"]': 'sometimes',
      },
      deviceId: '4b0c7f9e-2d1a-4c51-9a3e-0f6d2b8e7a11',
      mode: 'off',
    }),
  )
  expect(await new UserDeviceStore(dir).read()).toEqual({
    agents: { '["local","work"]': 'off', '["box","default"]': 'always' },
    deviceId: '4b0c7f9e-2d1a-4c51-9a3e-0f6d2b8e7a11',
  })
  // The key format is main's userDeviceAgentKey.
  expect(userDeviceAgentKey({ connection: null, profile: 'work' })).toBe('["local","work"]')
  expect(userDeviceAgentKey({ connection: 'box', profile: '' })).toBe('["box","default"]')
})

test('a missing or broken file is a fresh install: a device id is minted once and saved', async () => {
  for (const dir of [userData(), userData('{not json'), userData('{"deviceId":"UPPER-not-allowed"}')]) {
    const store = new UserDeviceStore(dir)
    const first = await store.read()
    expect(first.agents).toEqual({})
    expect(first.deviceId).toMatch(/^[a-z0-9-]{8,64}$/)
    expect((await store.read()).deviceId).toBe(first.deviceId)
    expect((await new UserDeviceStore(dir).read()).deviceId).toBe(first.deviceId)
    expect(saved(dir)['deviceId']).toBe(first.deviceId)
  }
})

test("saving the agents keeps the device id and the keys this build does not know (main's old `mode`)", async () => {
  const dir = userData(JSON.stringify({ deviceId: 'abcdef12-3456', mode: 'off', later: { x: 1 } }))
  const store = new UserDeviceStore(dir)
  await store.read()
  await store.saveAgents({ '["local","work"]': 'off' })
  expect(saved(dir)).toEqual({
    agents: { '["local","work"]': 'off' },
    deviceId: 'abcdef12-3456',
    mode: 'off',
    later: { x: 1 },
  })
})

const host = (more: Partial<DescriptorHost>): DescriptorHost => ({
  platform: 'linux',
  arch: 'x64',
  hostname: 'box',
  username: 'me',
  home: '/home/me',
  tmpdir: '/tmp',
  release: '6.6.0',
  version: '#1 SMP',
  env: {},
  appVersion: '1.0.0',
  toolsDirs: [],
  isFile: () => false,
  readdir: () => [],
  readText: () => {
    throw new Error('no file')
  },
  run: () => {
    throw new Error('no program')
  },
  findOnPath: () => null,
  ...more,
})

test('Linux: os-release names the system; bash is required, never sh', () => {
  const facts = detectDeviceFacts(
    host({
      isFile: file => file === '/usr/bin/bash',
      readText: () => 'NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 24.04.1 LTS"\n',
    }),
    'dev-1',
  )
  expect(facts.shell).toBe('/usr/bin/bash')
  expect(facts.descriptor).toMatchObject({
    os: 'linux',
    os_version: 'Ubuntu 24.04.1 LTS',
    shell: '/usr/bin/bash',
    shell_available: true,
    cwd: '/home/me',
    temp_dir: '/tmp',
    computer_use: false,
    device_id: 'dev-1',
  })
  const bare = detectDeviceFacts(host({}), 'dev-1')
  expect(bare.shell).toBeNull()
  expect(bare.descriptor).toMatchObject({
    shell: 'bash (not installed)',
    shell_available: false,
    os_version: 'Linux 6.6.0',
  })
})

test('macOS: sw_vers names the version, Darwin when it cannot be run', () => {
  const named = detectDeviceFacts(host({ platform: 'darwin', run: () => '15.2\n' }), 'd')
  expect(named.descriptor.os_version).toBe('macOS 15.2')
  expect(detectDeviceFacts(host({ platform: 'darwin', release: '24.2.0' }), 'd').descriptor.os_version).toBe(
    'macOS (Darwin 24.2.0)',
  )
})

test("Windows: build 22000 and later is 11; Git Bash beside Git, never System32's bash; paths in Git Bash form", () => {
  const programFilesBash = win32.join('C:\\Program Files', 'Git', 'bin', 'bash.exe')
  const facts = detectDeviceFacts(
    host({
      platform: 'win32',
      release: '10.0.22631',
      version: 'Windows 10 Pro',
      home: 'C:\\Users\\me',
      tmpdir: 'C:\\Users\\me\\AppData\\Local\\Temp',
      env: { LOCALAPPDATA: 'C:\\Users\\me\\AppData\\Local' },
      isFile: file => file === programFilesBash || file === 'C:\\Windows\\System32\\bash.exe',
      findOnPath: command => (command === 'bash' ? 'C:\\Windows\\System32\\bash.exe' : null),
    }),
    'd',
  )
  expect(facts.shell).toBe(programFilesBash)
  expect(facts.descriptor).toMatchObject({
    os: 'windows',
    os_version: 'Windows 11 Pro (build 10.0.22631)',
    cwd: '/c/Users/me',
    temp_dir: '/c/Users/me/AppData/Local/Temp',
  })
  const none = detectDeviceFacts(
    host({ platform: 'win32', release: '10.0.19045', version: 'Windows 10 Home' }),
    'd',
  )
  expect(none.descriptor).toMatchObject({
    shell: 'Git Bash (not installed)',
    shell_available: false,
    os_version: 'Windows 10 Home (build 10.0.19045)',
  })
  expect(shellPath('D:\\', 'win32')).toBe('/d')
  expect(shellPath('\\\\server\\share', 'win32')).toBe('//server/share')
})

test('the newest Hermes-installed cua-driver wins over one on PATH', () => {
  const facts = detectDeviceFacts(
    host({
      toolsDirs: ['/h/tools'],
      readdir: () => ['cua-driver-0.9.2', 'cua-driver-0.10.0', 'git-2.4'],
      isFile: file => file.endsWith('/cua-driver') || file === '/bin/bash',
      findOnPath: command => (command === 'cua-driver' ? '/usr/local/bin/cua-driver' : null),
    }),
    'd',
  )
  expect(facts.cuaDriver).toBe('/h/tools/cua-driver-0.10.0/cua-driver')
  expect(facts.descriptor.computer_use).toBe(true)
})

test('a declaration names the Off agents of that connection only; findOnPath honours PATHEXT', () => {
  const state = {
    agents: { '["box","b"]': 'off', '["box","a"]': 'off', '["local","c"]': 'off', '["box","z"]': 'always' },
    descriptor: detectDeviceFacts(host({}), 'd').descriptor,
  } as const
  expect(userDeviceDeclaration(state, 'box')).toMatchObject({
    mode: 'ask',
    off_profiles: ['a', 'b'],
    connection_id: 'box',
  })
  expect(userDeviceDeclaration(state, null)).toMatchObject({ off_profiles: ['c'], connection_id: 'local' })
  const dir = join(root, 'bin')
  expect(findOnPath('tool', { Path: `${dir};C:\\x` }, true, file => file === join(dir, 'tool.CMD'))).toBe(
    join(dir, 'tool.CMD'),
  )
})

test("a removed connection's agents lose their settings, saved, and every window hears it", async () => {
  const dir = userData()
  const pushed: unknown[] = []
  const devices = await UserDevices.open({
    userData: dir,
    hermesHome: join(dir, 'home'),
    appVersion: '1.0.0',
    platform: 'linux',
    env: {},
    broadcast: state => pushed.push(state.agents),
    log: {
      debug: () => undefined,
      info: () => undefined,
      warn: () => undefined,
      error: () => undefined,
      flush: () => undefined,
    },
    host: toolsDirs => host({ toolsDirs, isFile: file => file === '/bin/bash' }),
  })
  await devices.setMode({ connection: 'box', profile: 'work' }, 'off')
  await devices.setMode({ connection: null, profile: 'work' }, 'always')
  await devices.forgetConnection('box')
  expect(devices.state().agents).toEqual({ '["local","work"]': 'always' })
  expect(saved(dir)['agents']).toEqual({ '["local","work"]': 'always' })
  expect(pushed.at(-1)).toEqual({ '["local","work"]': 'always' })
  // Nothing saved for a connection with no settings: no write, no push.
  const pushes = pushed.length
  await devices.forgetConnection('never-saved')
  expect(pushed.length).toBe(pushes)
})

test('a command or its stdin is not held to the consent card cap: a large file write passes the channel', () => {
  const big = 'x'.repeat(3_000_000)
  const params = {
    device_id: 'dev-1',
    exec_id: 'e',
    command: `cat > f <<'EOF'\n${big}\nEOF`,
    grant: 'g',
    stdin: big,
  }
  expect(channels['userDevice.exec'].params.parse({ connection: null, session: 's', params }).ok).toBe(true)
})

/** A window's call, as main's IPC layer hands it to a handler. */
const CALLER: Caller = { windowId: 1 }

const openDevices = async (dir: string, warnings: string[] = []) =>
  UserDevices.open({
    userData: dir,
    hermesHome: join(dir, 'home'),
    appVersion: '1.0.0',
    platform: 'linux',
    env: {},
    broadcast: () => undefined,
    log: {
      debug: () => undefined,
      info: () => undefined,
      warn: (_scope, message) => void warnings.push(message),
      error: () => undefined,
      flush: () => undefined,
    },
    host: toolsDirs => host({ toolsDirs, isFile: file => file === '/bin/bash' }),
  })

/** The settings file can no longer be replaced (a folder now stands where it was). */
const breakSaves = (dir: string): void => {
  rmSync(join(dir, USER_DEVICE_SETTINGS_FILE))
  mkdirSync(join(dir, USER_DEVICE_SETTINGS_FILE, 'x'), { recursive: true })
}

test('a setting that cannot be saved is not applied either (main df9a7845f9)', async () => {
  const dir = userData()
  const devices = await openDevices(dir)
  breakSaves(dir)
  const agent = { connection: 'box', profile: 'work' }
  await expect(devices.setMode(agent, 'off')).rejects.toThrow()
  expect(devices.state().agents).toEqual({})
  // Still Ask: a grant is minted on the card's Allow.
  const handlers = devices.handlers()
  const answer = await handlers['userDevice.grant']({ agent, session: 's', scope: 'once' }, CALLER)
  expect(answer.ok).toBe(true)
})

test("a removed connection's grants are revoked even when its settings cannot be saved (main 3c1a99bd87)", async () => {
  const dir = userData()
  const warnings: string[] = []
  const devices = await openDevices(dir, warnings)
  const agent = { connection: 'box', profile: 'work' }
  await devices.setMode(agent, 'always')
  const handlers = devices.handlers()
  const caller = CALLER
  const deviceId = devices.state().descriptor.device_id
  const granted = await handlers['userDevice.authorize'](
    { connection: 'box', session: 's', params: { device_id: deviceId, profile: 'work' } },
    caller,
  )
  if (!granted.ok || !('grant' in granted.result)) throw new Error('no grant')
  breakSaves(dir)
  await devices.forgetConnection('box')
  expect(warnings).toEqual(["could not forget a removed connection's settings"])
  expect(devices.state().agents).toEqual({})
  expect(
    await handlers['userDevice.release'](
      {
        connection: 'box',
        session: 's',
        params: { device_id: deviceId, profile: 'work', grant: granted.result.grant },
      },
      caller,
    ),
  ).toEqual({ ok: true, result: { released: false } })
})

test("a removed connection ends an Ask agent's grants too: no saved setting is needed to revoke them", async () => {
  const devices = await openDevices(userData())
  const handlers = devices.handlers()
  const deviceId = devices.state().descriptor.device_id
  const agent = { connection: 'box', profile: 'asked' }
  const granted = await handlers['userDevice.grant']({ agent, session: 's', scope: 'session' }, CALLER)
  if (!granted.ok || !('grant' in granted.result)) throw new Error('no grant')
  await devices.forgetConnection('box')
  expect(
    await handlers['userDevice.release'](
      {
        connection: 'box',
        session: 's',
        params: { device_id: deviceId, profile: 'asked', grant: granted.result.grant },
      },
      CALLER,
    ),
  ).toEqual({ ok: true, result: { released: false } })
})

test('a deleted Always agent leaves nothing for a newcomer under its name: Ask, and the old grant is gone', async () => {
  const devices = await openDevices(userData())
  const handlers = devices.handlers()
  const deviceId = devices.state().descriptor.device_id
  const agent = { connection: null, profile: 'gone' }
  await devices.setMode(agent, 'always')
  const old = await handlers['userDevice.authorize'](
    { connection: null, session: 's', params: { device_id: deviceId, profile: 'gone' } },
    CALLER,
  )
  if (!old.ok || !('grant' in old.result)) throw new Error('no grant')
  await devices.forgetAgent(agent, null)
  expect(
    await handlers['userDevice.authorize'](
      { connection: null, session: 's', params: { device_id: deviceId, profile: 'gone' } },
      CALLER,
    ),
  ).toEqual({ ok: true, result: { ask: true } })
  expect(
    await handlers['userDevice.release'](
      {
        connection: null,
        session: 's',
        params: { device_id: deviceId, profile: 'gone', grant: old.result.grant },
      },
      CALLER,
    ),
  ).toEqual({ ok: true, result: { released: false } })
})

test('bash outside /bin and /usr/bin is found on PATH', () => {
  const facts = detectDeviceFacts(
    host({ findOnPath: command => (command === 'bash' ? '/opt/homebrew/bin/bash' : null) }),
    'd',
  )
  expect(facts.shell).toBe('/opt/homebrew/bin/bash')
  expect(facts.descriptor.shell_available).toBe(true)
})

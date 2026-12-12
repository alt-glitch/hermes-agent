/** A roster click is a permanent chat. A regular conversation with the same profile stays separate. */
import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { copyFileSync } from 'node:fs'
import { join } from 'node:path'

import { guard, sendPrompt } from './conversation.e2e.test'
import { HERMES, World, type AppWindow } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const click = async (window: AppWindow, selector: string) => {
  await window.waitFor(`!!document.querySelector(${JSON.stringify(selector)})`, selector)
  await window.click(selector)
}

for (const shell of ['portal', 'classic'] as const) {
  const prefs = shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {}
  const open = async (window: AppWindow) => {
    if (shell === 'classic') await click(window, '.classic-sidebar-tab:nth-child(2)')
    await click(window, shell === 'classic' ? '.bot-row-open' : '.portal-agent-card-main')
    return window.waitFor<string>('location.hash.startsWith("#/local-") && location.hash', 'the agent chat')
  }

  test(`${shell}: Bot Chat survives a newer side chat and restart`, async () => {
    const w = await World.create([{ text: 'Permanent answer.' }, { text: 'Separate answer.' }], {
      aux: 'Other chat',
    })
    world = w
    const first = await w.launch({ prefs })
    let route = ''
    await guard(w, first, 'bots-first-' + shell, async () => {
      route = await open(first)
      expect(w.requests().length).toBe(0)
      await sendPrompt(first, shell, 'A permanent question')
      await first.waitFor("document.body.innerText.includes('Permanent answer.')", 'the agent reply')
      await first.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the turn to end')
      await click(
        first,
        shell === 'classic' ? '.bot-row > button:last-child' : '.portal-agent-card-action:has(.codicon-add)',
      )
      await first.waitFor('location.hash === "#/"', 'new chat')
      await sendPrompt(first, shell, 'Another question')
      await first.waitFor("document.body.innerText.includes('Separate answer.')", 'the side reply')
      await first.waitFor(`!document.querySelector('[aria-label="Stop"]')`, 'the side turn to end')
    })
    const second = await w.launch({ prefs })
    await guard(w, second, 'bots-reopen-' + shell, async () => {
      expect(await open(second)).toBe(route)
      await second.waitFor("document.body.innerText.includes('Permanent answer.')", 'the stored reply')
      expect(await second.text('.response-text')).toContain('Permanent answer.')
      expect(w.requests().filter(request => request.body['tools'])).toHaveLength(2)
    })
  }, 120_000)
}

const fill = async (window: AppWindow, selector: string, value: string) => {
  const field = 'document.querySelector(' + JSON.stringify(selector) + ')'
  await window.waitFor('!!' + field, selector)
  await window.eval(field + '.focus()')
  await window.eval(field + '.select()')
  await window.type(value)
}

for (const shell of ['portal', 'classic'] as const) {
  test(`${shell}: create a named agent, receive only one introduction and reopen its Bot Chat`, async () => {
    const w = await World.create([{ text: 'I am a field researcher.' }, { text: 'Still here.' }], {
      aux: 'Field notes',
    })
    world = w
    const prefs = shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {}
    const first = await w.launch({ prefs })
    let route = ''
    await guard(w, first, 'create-agent-' + shell, async () => {
      if (shell === 'classic') await click(first, '.classic-sidebar-tab:nth-child(2)')
      await click(
        first,
        shell === 'classic' ? '.bot-create' : '.portal-machine-header button[aria-label^="New agent"]',
      )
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
    const second = await w.launch({ prefs })
    await guard(w, second, 'reopen-agent-' + shell, async () => {
      if (shell === 'classic') await click(second, '.classic-sidebar-tab:nth-child(2)')
      await click(
        second,
        shell === 'classic'
          ? '.bot-row-open[aria-label="Scout"]'
          : '.portal-agent-card-main[aria-label="Scout"]',
      )
      await second.waitFor(
        "document.body.innerText.includes('I am a field researcher.')",
        'the original introduction',
      )
      expect(await second.eval<string>('location.hash')).toBe(route)
      await sendPrompt(second, shell, 'Checking in')
      await second.waitFor("document.body.innerText.includes('Still here.')", 'the second answer')
      expect(w.requests().filter(request => request.body['tools'])).toHaveLength(2)
    })
  }, 120_000)
}

for (const shell of ['portal', 'classic'] as const) {
  test(
    shell + ': group chat routes mentions, renames, reopens and stops a second discussion',
    async () => {
      const w = await World.create(
        [{ text: '<b>Inert group reply</b>' }, { text: 'Delayed words '.repeat(80), chunk_delay: 0.3 }],
        { aux: 'Design' },
      )
      world = w
      for (const profile of ['work', 'review']) {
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
      const prefs = shell === 'classic' ? { 'hermes.desktop.agentShell.v1': 'false' } : {}
      const first = await w.launch({ prefs })
      await guard(w, first, 'group-create-' + shell, async () => {
        if (shell === 'classic') await click(first, '.classic-sidebar-tab:nth-child(2)')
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
        expect(await first.eval("document.querySelector('.group-choice input[value=work]').checked")).toBe(
          true,
        )
        await click(first, '.group-choice input[value=work]')
        await click(first, '.group-choice input[value=review]')
        await click(first, '.group-editor button[type=submit]')
        await first.waitFor(
          "document.querySelector('.group-history')?.innerText.includes('Added @review · Removed @work')",
          'the new roster is in the shared history',
        )
      })
      const second = await w.launch({ prefs })
      await guard(w, second, 'group-reopen-' + shell, async () => {
        if (shell === 'classic') await click(second, '.classic-sidebar-tab:nth-child(2)')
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
          "!document.querySelector('.group-working') && document.querySelector('.group-history')?.innerText.includes('Stopped')",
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
    },
    120000,
  )
}

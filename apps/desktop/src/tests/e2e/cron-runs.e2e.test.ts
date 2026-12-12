/** Stop an active run in the real scheduler, then open its retained transcript. */

import { afterEach, expect, test } from 'bun:test'
import { spawnSync } from 'node:child_process'
import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

import { field, isJsonArray, isJsonObject, parseJson } from '@hermes/wire'
import { guard, sendPrompt } from './conversation.e2e.test'
import { HERMES, until, World } from './world'

let world: World | null = null
afterEach(() => {
  world?.close()
  world = null
})

const action = (label: string) =>
  `[...document.querySelectorAll('.panel-action')].find(e => e.textContent.trim() === ${JSON.stringify(label)})`

test(`automation shortcuts: portal: guided setup and opt-in starter jobs`, async () => {
  const w = await World.create([{ text: 'Which time should I use for your briefing?' }])
  world = w
  const app = await w.launch()
  await guard(w, app, `automation-shortcuts-portal`, async () => {
    await sendPrompt(app, '/blueprint morning-brief')
    await app.waitFor(
      "document.body.innerText.includes('Which time should I use for your briefing?')",
      'the first setup question',
    )
    expect(w.requests().some(row => JSON.stringify(row.body).includes('Morning briefing'))).toBe(true)
    await sendPrompt(app, '/suggestions catalog')
    await app.waitFor("document.body.innerText.includes('Daily briefing')", 'suggested automations')
    await sendPrompt(app, '/suggest accept 1')
    await app.waitFor("document.body.innerText.includes('delivering to inbox')", 'schedule confirmation')
    const { jobs } = JSON.parse(readFileSync(join(w.home, 'cron/jobs.json'), 'utf8'))
    expect(jobs.length).toBe(1)
    expect(jobs[0].name).toBe('Daily briefing')
    expect(jobs[0].deliver).toBe('inbox')
    expect(jobs[0].origin.platform).toBe('local')
  })
})

test(`cron runs: portal: stop a scheduled job and view its history`, async () => {
  const w = await World.create([{ text: 'Still running. '.repeat(100), chunk_delay: 0.3 }])
  world = w
  mkdirSync(join(w.home, 'cron'))
  const jobs = [
    {
      id: 'digest',
      name: 'Daily digest',
      schedule: { kind: 'interval', minutes: 600, display: 'every 600m' },
      schedule_display: 'every 600m',
      prompt: 'Summarize reports',
      created_at: new Date().toISOString(),
      next_run_at: new Date(Date.now() + 3_600_000).toISOString(),
      repeat: { completed: 0, times: null },
      state: 'scheduled',
      enabled: true,
      deliver: 'inbox',
    },
  ]
  writeFileSync(join(w.home, 'cron/jobs.json'), JSON.stringify({ jobs }))
  const app = await w.launch()
  await guard(w, app, `cron-runs-portal`, async () => {
    await app.eval('location.hash = "#/cron"')
    await app.waitFor(`!!(${action('Trigger now')})`, 'the scheduled job')
    await app.click('.cron-history-toggle')
    await app.eval(`(${action('Trigger now')}).click()`)
    await until(
      async () => w.requests().some(row => JSON.stringify(row.body).includes('Summarize reports')) || null,
      65_000,
      'the scheduler to run the job',
    )
    await app.waitFor(
      `!!(${action('Stop')}) && !!document.querySelector('button.cron-attempt')`,
      'the live execution',
    )
    await app.eval(`(${action('Stop')}).click()`)
    await app.waitFor(
      "document.querySelector('.panel-outcome')?.textContent.includes('Run cancelled')",
      'the scheduler to confirm cancellation',
    )
    expect(await app.eval(`!!document.querySelector('[data-slot="inbox-nav-badge"]')`)).toBe(false)
    await app.click('button.cron-attempt')
    await app.waitFor(
      "document.body.innerText.includes('Summarize reports') && document.body.innerText.includes('Opened read-only')",
      'the stopped transcript',
    )
    expect(await app.eval("!!document.querySelector('[data-composer-input]')")).toBe(false)
  })
})

test('cron runs: portal: edit a script-only routine and preserve an unavailable destination', async () => {
  const w = await World.create([])
  world = w
  const output = join(w.home, 'cron/output/report')
  mkdirSync(output, { recursive: true })
  writeFileSync(join(output, '2025-03-03_12-00-00.md'), '# Run\n---\nQuarterly review is ready.\n')
  const path = join(w.home, 'cron/jobs.json')
  const jobs = [
    {
      id: 'report',
      name: 'Quarterly report',
      script: 'report.py',
      no_agent: true,
      prompt: '',
      enabled: false,
      state: 'paused',
      schedule: { kind: 'interval', minutes: 600, display: 'every 600m' },
      schedule_display: 'every 600m',
      deliver: 'local,room:team',
    },
  ]
  writeFileSync(path, JSON.stringify({ jobs }))
  const app = await w.launch()
  await guard(w, app, 'routine-script', async () => {
    await app.eval('location.hash = "#/cron"')
    await app.waitFor("!!document.querySelector('.cron-history-toggle')", 'the script routine')
    await app.click('.cron-history-toggle')
    await app.waitFor(
      "document.querySelector('.cron-attempt-error')?.textContent.includes('Quarterly review is ready.')",
      'its archived script output',
    )
    expect(await app.eval("!!document.querySelector('button.cron-attempt')")).toBe(false)
    await app.click('.routines-icon[aria-label="Edit routine"]')
    await app.waitFor(
      '!!document.querySelector(\'.cron-destinations input[value="bot-chat:default"]\')',
      'local Bot Chat as a destination',
    )
    expect(await app.eval('!!document.querySelector(\'.cron-destinations input[value="inbox"]\')')).toBe(
      false,
    )
    expect(
      await app.eval('document.querySelector(\'.cron-destinations input[value="room:team"]\').checked'),
    ).toBe(true)
    await app.click('.cron-destinations input[value="bot-chat:default"]')
    await app.click('.cron-form .app-dialog-button[data-variant="primary"]')
    await app.waitFor("!document.querySelector('.cron-form')", 'save without an agent prompt')
    const value = JSON.parse(readFileSync(path, 'utf8')).jobs[0]
    expect(value.deliver).toBe('local,room:team,bot-chat:default')
    expect(value.no_agent).toBe(true)
    expect(value.script).toBe('report.py')
  })
})

test(`cron blueprints: portal: change the weekday and schedule a skill from the catalog`, async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, `cron-blueprints-portal`, async () => {
    await app.eval('location.hash = "#/cron"')
    await app.waitFor("!!document.querySelector('.routines-new')", 'the routine editor')
    await app.click('.routines-new')
    await app.waitFor(
      `!!document.querySelector('.cron-form option[value="weekly-review"]')`,
      'server-supplied catalog',
    )
    await app.eval(`(() => {
          const select = document.querySelector('.cron-form select')
          select.value = 'weekly-review'
          select.dispatchEvent(new Event('change', {bubbles:true}))
        })()`)
    await app.waitFor("!!document.querySelector('.cron-form [name=day]')", 'the dropdown selection')
    await app.click('.cron-browse')
    await app.waitFor("document.activeElement?.classList.contains('cron-template-query')", 'template search')
    await app.type('weekly review')
    await app.waitFor(
      "document.querySelector('.cron-templates button strong')?.textContent==='Weekly review'",
      'category and title search',
    )
    await app.click('.cron-templates button')
    await app.waitFor(`!!document.querySelector('.cron-form [name=day]')`, 'the weekday field')
    expect(await app.eval(`document.querySelector('.cron-form input[type=time]').value`)).toBe('18:00')
    expect(await app.eval(`document.querySelector('.cron-destinations input[value=local]').checked`)).toBe(
      true,
    )
    await app.eval(`(() => {
        const select = document.querySelector('.cron-form select[name=day]')
        select.value = 'friday'
        select.dispatchEvent(new Event('change', {bubbles:true}))
      })()`)
    await app.click('.cron-form .app-dialog-button[data-variant="primary"]')
    await app.waitFor(
      "!document.querySelector('.cron-form') && document.querySelector('.panel-outcome')?.textContent.includes('Weekly review')",
      'the new scheduled job',
    )
    const saved = JSON.parse(readFileSync(join(w.home, 'cron/jobs.json'), 'utf8')).jobs[0]
    expect(saved.schedule.expr).toBe('0 18 * * 5')
    expect(saved.skills).toEqual(['weekly-review-planning'])
    expect(saved.deliver).toBe('local')
  })
})

test('routines: portal groups, detail and Undo restore a paused routine on its agent', async () => {
  const w = await World.create([])
  world = w
  const path = join(w.home, 'cron/jobs.json')
  mkdirSync(join(w.home, 'cron'))
  const jobs = Array.from({ length: 9 }, (_, index) => ({
    id: 'test' + index,
    name: 'Invoices ' + index,
    state: index === 0 ? 'paused' : index === 1 ? 'completed' : 'scheduled',
    enabled: index > 1,
    prompt: 'Review receipts from the previous week',
    deliver: 'inbox',
    schedule: { kind: 'cron', expr: '0 17 * * 5', display: '0 17 * * 5' },
    created_at: new Date().toISOString(),
    repeat: { completed: index, times: 15 },
    tags: ['billing'],
  }))
  writeFileSync(path, JSON.stringify({ jobs }))
  const app = await w.launch()
  await guard(w, app, 'routines-undo', async () => {
    await app.eval('location.hash="#/cron"')
    await app.waitFor(`document.querySelectorAll('.routines-group').length === 3`, 'grouped routines')
    await app.eval(`document.querySelector('.routines-list input[type="search"]').focus()`)
    await app.type('Invoices 0')
    await app.waitFor("document.querySelectorAll('.routines-card').length===1", 'filtered jobs')
    await app.click('.routines-card h2 button')
    await app.waitFor(
      "document.querySelector('.routines-prompt')?.innerText.includes('Review receipts')",
      'full details',
    )
    await app.click('.routines-card [aria-label="Delete"]')
    await app.waitFor(
      "!!document.querySelector('.app-dialog-button[data-variant=danger]')",
      'the delete question',
    )
    await app.click('.app-dialog-button[data-variant=danger]')
    await app.waitFor("!!document.querySelector('.routines-deleted')", 'the Undo banner')
    expect(JSON.parse(readFileSync(path, 'utf8')).jobs).toHaveLength(8)
    await app.click('.routines-deleted button')
    await app.waitFor("!document.querySelector('.routines-deleted')", 'undo confirmation')
    expect(JSON.parse(readFileSync(path, 'utf8')).jobs[0]).toEqual(jobs[0])
    await app.waitFor("!!document.querySelector('.routines-path button')", 'the neighboring routine')
    await app.click('.routines-path button')
    await app.waitFor(
      "document.querySelector('.routines-card h2')?.innerText.includes('Invoices 0')",
      'return to filtered list',
    )
    expect(await app.eval("document.querySelector('.routines-card .panel-pill').textContent")).toBe('paused')
  })
})

test('routines: portal sets a weekday, clock, run limit and previous-run context', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'routine-clock', async () => {
    await app.eval('location.hash="#/cron"')
    await app.waitFor("!!document.querySelector('.routines-new')", 'new routine')
    await app.click('.routines-new')
    await app.waitFor("!!document.querySelector('.cron-form textarea')", 'routine form')
    await app.eval("document.querySelector('.cron-form textarea').focus()")
    await app.type('File receipts')
    const choose = async (selector: string, value: string) => {
      await app.waitFor(`!!document.querySelector(${JSON.stringify(selector)})`, selector)
      await app.eval(
        `((e)=>{ Object.getOwnPropertyDescriptor(Object.getPrototypeOf(e),'value').set.call(e,${JSON.stringify(value)}); e.dispatchEvent(new Event('input',{bubbles:true})); e.dispatchEvent(new Event('change',{bubbles:true})) })(document.querySelector(${JSON.stringify(selector)}))`,
      )
    }
    await choose('.cron-frequency', 'weekly')
    await choose('.cron-weekday', '5')
    await choose('.cron-form input[type=time]', '14:20')
    await app.click('.cron-advanced summary')
    await choose('.cron-limit', '6')
    await app.click('.cron-remember')
    await app.click('.cron-form .app-dialog-button[data-variant=primary]')
    await app.waitFor("!!document.querySelector('.routines-card')", 'saved routine')
    const job = JSON.parse(readFileSync(join(w.home, 'cron/jobs.json'), 'utf8')).jobs[0]
    expect(job.schedule.expr).toBe('20 14 * * 5')
    expect(job.repeat.times).toBe(6)
    expect(job.context_from).toEqual(['self'])
    await app.click('.routines-card .routines-icon[aria-label="Edit routine"]')
    await app.waitFor(
      "document.querySelector('.cron-limit')?.value==='6' && document.querySelector('.cron-remember')?.checked",
      'advanced settings restored',
    )
    expect(await app.eval("document.querySelector('.cron-form input[type=time]').value")).toBe('14:20')
  })
})

test('routines: portal starts a separate unsent setup chat and keeps the other draft', async () => {
  const w = await World.create([])
  world = w
  const app = await w.launch()
  await guard(w, app, 'routine-chat', async () => {
    await app.waitFor("!!document.querySelector('[data-composer-input]')", 'the first draft')
    await app.eval("document.querySelector('[data-composer-input]').focus()")
    await app.type('Unsent notes')
    await app.eval('location.hash="#/cron"')
    await app.waitFor("!!document.querySelector('.routines-new')", 'new routine')
    await app.click('.routines-new')
    await app.waitFor("!!document.querySelector('.cron-chat')", 'create in chat')
    await app.click('.cron-chat')
    await app.waitFor(
      "document.querySelector('[data-composer-input]')?.textContent.includes('Set up a routine that')",
      'unsent routine setup',
    )
    expect(
      await app.eval("document.querySelector('[data-composer-input]').textContent.includes('Unsent notes')"),
    ).toBe(false)
    await app.waitFor(
      `!!document.querySelector('[role="tab"][aria-label="Unsent notes"]')`,
      'the first draft tab',
    )
    await app.click('[role="tab"][aria-label="Unsent notes"]')
    await app.waitFor(
      "document.querySelector('[data-composer-input]')?.textContent.includes('Unsent notes')",
      'the original unsent text',
    )
    expect(w.requests().length).toBe(0)
  })
})

test('routines: portal resumes and runs a paused job only after review', async () => {
  const w = await World.create([{ text: 'Report complete.' }])
  world = w
  const dir = join(w.home, 'cron')
  mkdirSync(dir)
  const path = join(dir, 'jobs.json')
  const future = new Date(Date.now() + 3_600_000).toISOString()
  const job = {
    id: 'report',
    name: 'Monthly report',
    prompt: 'Review monthly reports',
    enabled: false,
    state: 'paused',
    paused_reason: 'Needs review',
    deliver: 'local',
    schedule: { kind: 'interval', minutes: 120, display: 'every 120m' },
    next_run_at: future,
    repeat: { completed: 2, times: 4 },
  }
  writeFileSync(path, JSON.stringify({ jobs: [job] }))
  const app = await w.launch()
  await guard(w, app, 'routine-resume', async () => {
    await app.eval('location.hash="#/cron"')
    const menu = "document.querySelector('.cron-run-options')"
    const item = `[...document.querySelectorAll('[role="menuitem"]')].find(e => e.textContent.trim() === 'Resume and run')`
    const review = async () => {
      await app.waitFor(`!!${menu} && !${menu}.disabled`, 'run options')
      await app.eval(`${menu}.focus()`)
      await app.press('Enter')
      await app.waitFor(`!!(${item})`, 'the explicit resume option')
    }
    await review()
    const edited = { ...job, name: 'Expense report', prompt: 'Review recent expenses' }
    writeFileSync(path, JSON.stringify({ jobs: [edited] }))
    await app.waitFor(
      "document.querySelector('.routines-card h2')?.innerText.includes('Expense report')",
      'the latest instructions',
    )
    await app.eval(`(${item}).click()`)
    await app.waitFor(
      "document.querySelector('.panel-outcome')?.textContent.includes('changed')",
      'stale action refused',
    )
    expect(storedJobs(w.home)[0]).toEqual(edited)
    expect(w.requests()).toHaveLength(0)
    await review()
    await app.eval(`(${item}).click()`)
    await app.waitFor(`!!(${action('Pause')}) && !${menu}`, 'resumed')
    await app.waitFor(
      "document.querySelector('.panel-outcome')?.textContent.includes('triggered')",
      'the result',
      65_000,
    )
    const saved = storedJobs(w.home)[0]
    expect(field(saved, 'enabled')).toBe(true)
    expect(field(saved, 'last_status')).toBe('ok')
    expect(field(saved, 'repeat')).toEqual(job.repeat)
    expect(Date.parse(String(field(saved, 'next_run_at')))).toBe(Date.parse(future))
    expect(w.requests().filter(request => JSON.stringify(request.body).includes(edited.prompt))).toHaveLength(
      1,
    )
  })
})

const createWorkAgent = (w: World) => {
  const env = { ...process.env, HOME: w.dir, USERPROFILE: w.dir, HERMES_HOME: w.home }
  const created = spawnSync(HERMES, ['profile', 'create', 'work'], { env, cwd: w.dir, timeout: 30000 })
  expect(created.status).toBe(0)
  const work = join(w.home, 'profiles', 'work')
  for (const file of ['config.yaml', '.env']) copyFileSync(join(w.home, file), join(work, file))
  return work
}

const storedJobs = (home: string) => {
  const jobs = field(parseJson(readFileSync(join(home, 'cron/jobs.json'), 'utf8')), 'jobs')
  if (!isJsonArray(jobs)) throw new Error('Expected an array in cron/jobs.json')
  return jobs
}

test('routines: portal keeps equal job IDs on separate agents', async () => {
  const w = await World.create([])
  world = w
  const work = createWorkAgent(w)
  for (const home of [w.home, work]) {
    mkdirSync(join(home, 'cron'), { recursive: true })
    const jobs = [
      {
        id: 'invoices',
        name: 'Invoices',
        prompt: home === work ? 'Review supplier bills' : 'Review household bills',
        schedule: { kind: 'cron', expr: '0 15 * * 1', display: '0 15 * * 1' },
        next_run_at: new Date(Date.now() + 3_600_000).toISOString(),
        state: 'scheduled',
        enabled: true,
        deliver: 'inbox',
      },
    ]
    writeFileSync(join(home, 'cron/jobs.json'), JSON.stringify({ jobs }))
  }
  const app = await w.launch()
  await guard(w, app, 'routines-profiles', async () => {
    await app.eval('location.hash="#/cron"')
    await app.waitFor("document.querySelectorAll('.routines-card').length===2", 'both owners in one list')
    await app.eval(`document.querySelector('.routines-list input[type="search"]').focus()`)
    await app.type('work bills')
    await app.waitFor(
      "document.querySelectorAll('.routines-card').length===1",
      'one match across agent and prompt',
    )
    await app.click('.routines-card h2 button')
    await app.waitFor(
      "document.querySelector('.routines-prompt')?.innerText.includes('supplier')",
      'the work routine',
    )
    await app.eval(`(${action('Pause')}).click()`)
    await app.waitFor(`!!(${action('Resume')})`, 'the work job paused')
    expect(field(storedJobs(work)[0], 'enabled')).toBe(false)
    expect(field(storedJobs(w.home)[0], 'enabled')).toBe(true)
    await app.click('.routines-card [aria-label="Delete"]')
    await app.waitFor(
      "!!document.querySelector('.app-dialog-button[data-variant=danger]')",
      'the delete question',
    )
    await app.click('.app-dialog-button[data-variant=danger]')
    await app.waitFor(
      "document.querySelector('.routines-prompt')?.innerText.includes('household')",
      'the other agent selected after deletion',
    )
    expect(storedJobs(work)).toHaveLength(0)
    expect(storedJobs(w.home)).toHaveLength(1)
    await app.click('.routines-deleted button')
    await app.waitFor("!document.querySelector('.routines-deleted')", 'undo on the original owner')
    expect(field(storedJobs(work)[0], 'enabled')).toBe(false)
    expect(field(storedJobs(w.home)[0], 'enabled')).toBe(true)
  })
})

test('routines: portal creates on the chosen agent and preserves a stale editor draft', async () => {
  const w = await World.create([])
  world = w
  const work = createWorkAgent(w)
  const app = await w.launch()
  await guard(w, app, 'routines-stale-editor', async () => {
    await app.eval('location.hash="#/cron"')
    await app.waitFor("!!document.querySelector('.routines-new')", 'a new routine')
    await app.click('.routines-new')
    await app.waitFor("!!document.querySelector('.cron-form .routines-agent select')", 'agent picker')
    await app.eval("document.querySelector('.cron-form input').focus()")
    await app.type('Bills')
    await app.eval("document.querySelector('.cron-form textarea').focus()")
    await app.type('Review invoices')
    expect(await app.eval("document.querySelector('.cron-form textarea').value")).toBe('Review invoices')
    await app.eval(`(() => {
      const select = document.querySelector('.cron-form .routines-agent select')
      select.value = 'work'
      select.dispatchEvent(new Event('change', { bubbles: true }))
    })()`)
    await app.waitFor(
      "document.querySelector('.cron-form .routines-agent select')?.value === 'work'",
      'the work agent',
    )
    const save = '.cron-form .app-dialog-button[data-variant="primary"]'
    expect(await app.eval("document.querySelector('.cron-form input').value")).toBe('Bills')
    expect(await app.eval("document.querySelector('.cron-form textarea').value")).toBe('Review invoices')
    await app.click(save)
    await app.waitFor(
      "!document.querySelector('.cron-form') && document.querySelector('.routines-card h2')?.innerText.includes('Bills')",
      'the saved work routine',
    )
    const path = join(work, 'cron/jobs.json')
    const document = parseJson(readFileSync(path, 'utf8'))
    const jobs = field(document, 'jobs')
    if (!isJsonObject(document) || !isJsonArray(jobs) || !isJsonObject(jobs[0]))
      throw new Error('Expected a saved work routine')
    expect(jobs).toHaveLength(1)
    expect(field(jobs[0], 'prompt')).toBe('Review invoices')
    await app.click('.routines-icon[aria-label="Edit routine"]')
    await app.waitFor("!!document.querySelector('.cron-form textarea')", 'the edit form')
    await app.eval("document.querySelector('.cron-form textarea').select()")
    await app.type('Review quarterly invoices')
    const updated = { ...jobs[0], name: 'Expenses', prompt: 'Review travel expenses' }
    writeFileSync(path, JSON.stringify({ ...document, jobs: [updated] }))
    await app.waitFor(
      "document.querySelector('.routines-card h2')?.innerText.includes('Expenses')",
      'a background refresh during editing',
    )
    await app.click(save)
    await app.waitFor(
      "document.querySelector('.app-dialog-error')?.innerText.includes('changed')",
      'a version conflict',
    )
    expect(await app.eval("document.querySelector('.cron-form textarea').value")).toBe(
      'Review quarterly invoices',
    )
    expect(field(storedJobs(work)[0], 'prompt')).toBe('Review travel expenses')
  })
})

test('routines: portal refresh retries a failed read without reviving a missing link', async () => {
  const w = await World.create([])
  world = w
  const path = join(w.home, 'cron/jobs.json')
  mkdirSync(join(w.home, 'cron'))
  const jobs = Array.from({ length: 9 }, (_, index) => ({
    id: 'saved' + index,
    name: index === 0 ? 'Receipts' : 'Other ' + index,
    state: 'paused',
    enabled: false,
    prompt: 'Review the report',
    deliver: 'inbox',
    schedule: { kind: 'cron', expr: '0 16 * * 1', display: '0 16 * * 1' },
  }))
  writeFileSync(path, JSON.stringify({ jobs }))
  const app = await w.launch()
  await guard(w, app, 'routines-refresh', async () => {
    await app.eval('location.hash="#/cron?profile=default&job=missing"')
    const search = "document.querySelector('.routines-list input[type=search]')"
    await app.waitFor(`!!${search}`, 'the list after an obsolete link')
    await app.eval(`${search}.focus()`)
    const key = "new KeyboardEvent('keydown',{key:'r',bubbles:true,cancelable:true})"
    expect(await app.eval(`${search}.dispatchEvent(${key})`)).toBe(true)
    await app.type('Receipts')
    await app.waitFor(
      "document.querySelectorAll('.routines-card').length===1",
      'the list can still be filtered',
    )
    writeFileSync(path, '[')
    expect(await app.eval(`document.body.dispatchEvent(${key})`)).toBe(false)
    await app.waitFor("!!document.querySelector('.panel [role=alert] button')", 'failed refresh with retry')
    expect(await app.eval("document.querySelector('.routines-card h2').textContent")).toBe('Receipts')
    writeFileSync(
      path,
      JSON.stringify({ jobs: [...jobs, { ...jobs[0], id: 'missing', name: 'Other receipts' }] }),
    )
    await app.click('.panel [role=alert] button')
    await app.waitFor(
      "document.querySelectorAll('.routines-card').length===2",
      'updated list, old link is consumed',
    )
    expect(await app.eval(`${search}.value`)).toBe('Receipts')
  })
})

test('routines: a failed script reports the error and retries without advancing its schedule', async () => {
  const w = await World.create([])
  world = w
  mkdirSync(join(w.home, 'cron'), { recursive: true })
  mkdirSync(join(w.home, 'scripts'), { recursive: true })
  const script = join(w.home, 'scripts/report.py')
  writeFileSync(script, "raise SystemExit('Report unavailable')\n")
  const future = new Date(Date.now() + 3_600_000).toISOString()
  const job = {
    id: 'report',
    name: 'Sales report',
    script: 'report.py',
    no_agent: true,
    prompt: '',
    enabled: true,
    state: 'scheduled',
    deliver: 'local',
    schedule: { kind: 'interval', minutes: 120, display: 'every 120m' },
    next_run_at: future,
    repeat: { completed: 1, times: 4 },
  }
  writeFileSync(join(w.home, 'cron/jobs.json'), JSON.stringify({ jobs: [job] }))
  const app = await w.launch()
  await guard(w, app, 'routine-retry', async () => {
    await app.eval('location.hash="#/cron"')
    await app.waitFor(`!!(${action('Trigger now')})`, 'the report')
    await app.eval(`(${action('Trigger now')}).click()`)
    await app.waitFor(
      `!!(${action('Retry')}) && document.querySelector('.panel-outcome[data-tone=error]')?.textContent.includes('Report unavailable')`,
      'the failed run and its retry action',
      65_000,
    )
    expect(field(storedJobs(w.home)[0], 'last_status')).toBe('error')
    await app.click('.routines-card h2 button')
    await app.waitFor(
      "document.querySelector('.cron-last-error')?.textContent.includes('Report unavailable')",
      'last failure in routine details',
    )
    writeFileSync(script, "print('Report ready')\n")
    await app.eval(`(${action('Retry')}).click()`)
    await app.waitFor(
      `!!(${action('Trigger now')}) && document.querySelector('.panel-outcome[data-tone=success]')?.textContent.includes('triggered') && !document.querySelector('.cron-last-error')`,
      'successful retry clears the failure',
      65_000,
    )
    const saved = storedJobs(w.home)[0]
    expect(field(saved, 'last_status')).toBe('ok')
    expect(field(saved, 'repeat')).toEqual(job.repeat)
    expect(Date.parse(String(field(saved, 'next_run_at')))).toBe(Date.parse(future))
    expect(w.requests()).toHaveLength(0)
  })
}, 150_000)

test('routines: scrolling the run history keeps the newest attempts and loads older batches', async () => {
  const w = await World.create([])
  world = w
  const output = join(w.home, 'cron/output/report')
  mkdirSync(output, { recursive: true })
  for (let i = 0; i < 41; i++) {
    const minute = String(i).padStart(2, '0')
    writeFileSync(join(output, '2025-03-03_12-' + minute + '-00.md'), '# Run\n---\nDigest ' + minute + '\n')
  }
  const job = {
    id: 'report',
    name: 'Quarterly report',
    script: 'report.py',
    no_agent: true,
    prompt: '',
    enabled: false,
    state: 'paused',
    deliver: 'local',
    schedule: { kind: 'interval', minutes: 600, display: 'every 600m' },
    schedule_display: 'every 600m',
  }
  writeFileSync(join(w.home, 'cron/jobs.json'), JSON.stringify({ jobs: [job] }))
  const app = await w.launch()
  await guard(w, app, 'routine-more', async () => {
    await app.eval('location.hash = "#/cron"')
    await app.waitFor("!!document.querySelector('.cron-history-toggle')", 'the archived report')
    await app.click('.cron-history-toggle')
    const previews = "[...document.querySelectorAll('.cron-attempt-error')].map(e => e.textContent)"
    const end = "document.querySelector('.cron-history .panel-action')"
    await app.waitFor(previews + '.length === 20 && !!' + end, 'the first batch')
    await app.eval(end + '.scrollIntoView()')
    await app.waitFor(previews + '.length === 40 && !!' + end, 'the next batch')
    await app.eval(end + '.scrollIntoView()')
    await app.waitFor(previews + '.length === 41 && !' + end, 'the end of history')
    expect(await app.eval(previews)).toEqual(
      Array.from({ length: 41 }, (_, i) => 'Digest ' + String(40 - i).padStart(2, '0')),
    )
  })
})

test('notifications: portal opens the owning agent’s report and dismisses only that run', async () => {
  const w = await World.create([])
  world = w
  const work = createWorkAgent(w)
  const seed = (home: string, at: number, silent: boolean) => {
    const job = {
      id: 'briefing',
      name: home === work ? 'Team briefing' : 'Personal briefing',
      prompt: home === work ? 'Summarize work news' : 'Personal digest',
      schedule: { kind: 'cron', expr: '0 8 * * *', display: '0 8 * * *' },
      state: 'paused',
      enabled: false,
      deliver: 'local',
      last_run_at: new Date(at).toISOString(),
      last_status: 'ok',
      last_run_silent: silent,
    }
    mkdirSync(join(home, 'cron'), { recursive: true })
    writeFileSync(join(home, 'cron/jobs.json'), JSON.stringify({ jobs: [job] }))
  }
  const now = Date.now()
  seed(w.home, now, true)
  seed(work, now - 60000, false)
  const app = await w.launch()
  await guard(w, app, 'routine-notice', async () => {
    const bell = '.portal-nav-row[aria-label="Notifications"]'
    const card = '.tray-card[data-routine=true]'
    const shown = `document.querySelector('${card}')`
    await app.waitFor(`!!document.querySelector('${bell}')`, 'the notification bell')
    await app.click(bell)
    await app.waitFor(`${shown}?.innerText.includes('Team briefing')`, 'the most recent non-silent result')
    await app.screenshot(join(w.dir, 'routine-notice.png'))
    await app.click(card + ' .tray-card-action')
    await app.waitFor(
      "document.querySelector('.routines-prompt')?.innerText.includes('Summarize work news')",
      'the correct owner despite duplicate job IDs',
    )
    await app.click(bell)
    await app.waitFor(`!!${shown} && !${shown}.querySelector('.tray-badge')`, 'the result now read')
    await app.click(card + ' .tray-card-clear')
    await app.waitFor(`!${shown}`, 'this run dismissed')
    await app.press('Escape')
    await app.waitFor("!document.querySelector('.tray')", 'the closed tray')
    seed(work, now, false)
    await app.click(bell)
    await app.waitFor(`!!${shown}?.querySelector('.tray-badge')`, 'a new report from the same routine')
  })
})

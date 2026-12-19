// The Setup window: asks the installer for its stages, runs them one by one, and shows each as it runs
// (src-tauri/src/lib.rs runs the installer; this file only draws what it reports). Built to setup.js by
// `just setup build`.

interface Stage {
  readonly name: string
  readonly title: string
  readonly needs_user_input: boolean
}
interface Manifest {
  readonly stages: readonly Stage[]
}
/** The installer's result line for one stage. */
interface Frame {
  readonly ok: boolean
  readonly skipped: boolean
  readonly reason: string | null
}
/** What Setup found before changing anything (src-tauri/src/marker.rs). */
interface InstallState {
  readonly installed: { readonly commit: string; readonly branch: string | null } | null
  readonly held: string | null
  /** Started with `--update`: the window updates Hermes instead of installing it. */
  readonly update: boolean
}
interface Line {
  readonly stream: 'stdout' | 'stderr'
  readonly text: string
}

const tauri = window.__TAURI__.core
const ANSI = new RegExp(`${String.fromCharCode(27)}\\[[0-9;?]*[ -/]*[@-~]`, 'g')
/** The command that finishes a stage Setup leaves for a terminal. */
const LATER: Readonly<Record<string, string>> = { setup: 'hermes setup', gateway: 'hermes gateway install' }

function element(id: string): HTMLElement {
  const found = document.getElementById(id)
  if (found === null) throw new Error(`the page has no #${id}`)
  return found
}

function checkbox(id: string): HTMLInputElement {
  const found = element(id)
  if (!(found instanceof HTMLInputElement)) throw new Error(`#${id} is not an input`)
  return found
}

function show(screen: 'welcome' | 'progress' | 'success'): void {
  for (const name of ['welcome', 'progress', 'success']) element(name).hidden = name !== screen
}

function append(text: string): void {
  const output = element('output')
  output.textContent += `${text.replace(ANSI, '')}\n`
  output.scrollTop = output.scrollHeight
}

function fail(title: string | null, reason: string, heading = 'Hermes could not be installed'): void {
  element('cancel').hidden = true
  element('progress-title').textContent = heading
  element('failure-stage').textContent = title === null ? '' : `The step “${title}” did not finish.`
  element('failure-reason').textContent = reason
  const output = element('output-box')
  if (output instanceof HTMLDetailsElement) output.open = true
  element('failure').hidden = false
  void showLogPath()
}

/** Names the installer log under the failure (src-tauri/src/install_log.rs). */
async function showLogPath(): Promise<void> {
  const note = element('log-path')
  note.textContent = `Log: ${await tauri.invoke<string>('log_path')}`
  note.hidden = false
}

async function install(): Promise<void> {
  element('stages').replaceChildren()
  element('output').textContent = ''
  element('progress-title').textContent = 'Installing Hermes'
  element('failure').hidden = true
  const cancel = element('cancel')
  if (cancel instanceof HTMLButtonElement) cancel.disabled = false
  cancel.hidden = false
  show('progress')
  let manifest: Manifest
  try {
    manifest = await tauri.invoke<Manifest>('manifest')
  } catch (error) {
    fail(null, String(error))
    return
  }
  const rows = new Map<string, HTMLLIElement>()
  for (const stage of manifest.stages) {
    const row = document.createElement('li')
    row.textContent = stage.title
    row.dataset['state'] = 'waiting'
    row.dataset['stage'] = stage.name
    element('stages').append(row)
    rows.set(stage.name, row)
  }
  const options = { gatewayService: checkbox('gateway-service').checked }
  const later = await runStages(manifest.stages, rows, options)
  if (later === null) return
  cancel.hidden = true
  const note = element('skipped')
  note.hidden = later.length === 0
  note.textContent = later
    .map(
      stage =>
        `${stage.title} was left for later: run \`${LATER[stage.name] ?? `hermes ${stage.name}`}\` in a terminal.`,
    )
    .join(' ')
  show('success')
}

/** Runs `stages` in order, one after another; the stages left for a terminal, or null when one failed. */
async function runStages(
  stages: readonly Stage[],
  rows: ReadonlyMap<string, HTMLLIElement>,
  options: { readonly gatewayService: boolean },
): Promise<Stage[] | null> {
  const [stage, ...rest] = stages
  if (stage === undefined) return []
  const row = rows.get(stage.name)
  if (row === undefined) return runStages(rest, rows, options)
  row.dataset['state'] = 'running'
  const onLine = new tauri.Channel<Line>(line => append(line.text))
  let frame: Frame
  try {
    frame = await tauri.invoke<Frame>('run_stage', { name: stage.name, options, onLine })
  } catch (error) {
    row.dataset['state'] = 'failed'
    fail(stage.title, String(error))
    return null
  }
  if (!frame.ok) {
    row.dataset['state'] = 'failed'
    fail(stage.title, frame.reason ?? 'The installer reported a failure; see the output.')
    return null
  }
  row.dataset['state'] = frame.skipped ? 'skipped' : 'done'
  const later = await runStages(rest, rows, options)
  return later === null ? null : frame.skipped && stage.needs_user_input ? [stage, ...later] : later
}

/** `--update`: runs `hermes update` (src-tauri/src/update.rs) as one step, its output live. */
async function update(): Promise<void> {
  const title = 'Update Hermes Agent'
  const row = document.createElement('li')
  row.textContent = title
  row.dataset['state'] = 'running'
  row.dataset['stage'] = 'update'
  element('stages').replaceChildren(row)
  element('output').textContent = ''
  element('progress-title').textContent = 'Updating Hermes'
  element('failure').hidden = true
  show('progress')
  try {
    await tauri.invoke('run_update', { onLine: new tauri.Channel<Line>(line => append(line.text)) })
  } catch (error) {
    row.dataset['state'] = 'failed'
    fail(title, String(error), 'Hermes could not be updated')
    return
  }
  row.dataset['state'] = 'done'
  element('ready-title').textContent = 'Hermes is up to date'
  show('success')
}

/** "Open logs": the log's folder in the file manager; a failure is said under the button. */
async function openLogs(): Promise<void> {
  const button = element('open-logs')
  const problem = element('open-logs-error')
  problem.hidden = true
  if (button instanceof HTMLButtonElement) button.disabled = true
  try {
    await tauri.invoke('open_log_dir')
  } catch (error) {
    problem.textContent = String(error)
    problem.hidden = false
  } finally {
    if (button instanceof HTMLButtonElement) button.disabled = false
  }
}

async function openDesktop(): Promise<void> {
  const problem = element('open-error')
  problem.hidden = true
  try {
    await tauri.invoke('open_desktop')
  } catch (error) {
    problem.textContent = String(error)
    problem.hidden = false
  }
}

/** Says what is there already: a finished install (installing again repairs it) or an update that holds
 * it. Started with `--update`, updates instead. */
async function describe(): Promise<void> {
  const state = await tauri.invoke<InstallState>('install_state')
  if (state.update) {
    updating = true
    await update()
    return
  }
  const lines: string[] = []
  if (state.installed !== null) {
    const { commit, branch } = state.installed
    lines.push(`Hermes Agent is installed (${commit.slice(0, 12)}${branch === null ? '' : ` on ${branch}`}).`)
    element('install').textContent = 'Repair'
  }
  if (state.held !== null) lines.push(state.held)
  const note = element('state')
  note.textContent = lines.join(' ')
  note.hidden = lines.length === 0
}

let updating = false
void describe()
element('install').addEventListener('click', () => void install())
element('cancel').addEventListener('click', () => {
  const cancel = element('cancel')
  if (cancel instanceof HTMLButtonElement) cancel.disabled = true
  void tauri.invoke('cancel_install')
})
element('retry').addEventListener('click', () => void (updating ? update() : install()))
element('open-desktop').addEventListener('click', () => void openDesktop())
element('open-logs').addEventListener('click', () => void openLogs())

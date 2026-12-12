/** @jsxImportSource @stencil-hq/tern */
import {
  newRequestId,
  type Child,
  type ChildAction,
  type Delegation,
  type Process,
  type SessionId,
  type WireClient,
} from '@hermes/wire'
import type { Pane } from './pane'

export class Activity {
  readonly processes = new Map<string, Process>()
  readonly delegations = new Map<string, Delegation>()

  async load(client: WireClient, session: SessionId) {
    const beforeJobs = new Map(this.processes)
    const beforeTeams = new Map(this.delegations)
    const [jobs, teams] = await Promise.all([
      client.call('processes.list', { session }),
      client.call('delegations.list', { session }),
    ])
    // An event delivered while loading is newer than the list response.
    for (const job of jobs.processes)
      if (this.processes.get(job.id) === beforeJobs.get(job.id)) this.processes.set(job.id, job)
    for (const team of teams.delegations)
      if (this.delegations.get(team.id) === beforeTeams.get(team.id)) this.delegations.set(team.id, team)
  }
}

function processCard(app: Pane, job: Process) {
  const live = job.state.kind === 'running'
  const status = live ? 'running' : job.state.kind === 'exited' && job.state.code === 0 ? 'done' : 'error'
  const chat = app.chat
  return (
    <card
      key={'proc-' + job.id}
      status={status}
      head={job.command}
      meta={job.state.kind}
      icon="terminal"
      collapsible
      collapsed={!live}
    >
      <code>{job.output.tail || job.cwd}</code>
      {live && (
        <button
          icon="stop"
          onClick={() =>
            app.run(async () => {
              const updated = await app.client.call('processes.stop', { session: chat.id, process: job.id })
              chat.activity.processes.set(updated.id, updated)
            })
          }
        >
          Stop process
        </button>
      )}
    </card>
  )
}

function childCard(app: Pane, delegation: string, task: Child) {
  const { state, session } = task
  const chat = app.chat
  const status =
    state.kind === 'succeeded'
      ? 'done'
      : state.kind === 'queued'
        ? 'pending'
        : state.kind === 'running'
          ? 'running'
          : state.kind === 'interrupted'
            ? 'aborted'
            : 'failed'
  async function control(action: ChildAction) {
    const result = await app.client.call('delegations.control', {
      session: chat.id,
      delegation,
      subagent: task.subagent,
      request: newRequestId(),
      action,
    })
    if (!result.accepted) throw new Error('This subagent has already stopped.')
    if (action.kind === 'steer' && action.message === chat.draft.text) chat.draft.take()
  }
  return (
    <agent
      key={'agent-' + task.subagent}
      name={task.subagent}
      task={task.goal}
      model={task.model ?? ''}
      status={status}
      collapsible
      collapsed={status === 'done'}
    >
      {'summary' in state && <md>{state.summary}</md>}
      {'error' in state && <text tone="error">{state.error}</text>}
      {state.kind === 'running' && <text>{state.activity ?? String(state.tools) + ' calls'}</text>}
      <row>
        {session && <button onClick={() => app.run(() => app.open(session))}>View chat</button>}
        {status === 'running' && (
          <button icon="stop" onClick={() => app.run(() => control({ kind: 'stop' }))}>
            Stop
          </button>
        )}
        {status === 'running' && (
          <button
            icon="send"
            disabled={!chat.draft.text.trim() || !!chat.form}
            onClick={() => app.run(() => control({ kind: 'steer', message: chat.draft.text }))}
          >
            Send draft to agent
          </button>
        )}
      </row>
    </agent>
  )
}

export function activity(app: Pane) {
  const { delegations, processes } = app.chat.activity
  if (!delegations.size && !processes.size) return null
  return (
    <card key="activity" head="Background work" icon="activity" collapsible>
      {Array.from(processes.values(), job => processCard(app, job))}
      {Array.from(delegations.values(), group =>
        group.children.map(child => childCard(app, group.id, child)),
      )}
    </card>
  )
}

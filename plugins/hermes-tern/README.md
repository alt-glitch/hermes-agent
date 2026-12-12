# hermes-tern

Hermes for [Tern](https://stencil.so/tern) brings chat to a native Tern pane. The agent can link
pull requests to the conversation and write review guides that appear alongside the messages.

The plugin includes a standalone Node frontend. Install it from the copy shipped with Hermes and run it
in a Tern pane. The first launch attaches to the current profile's gateway.

```sh
hermes plugins install hermes-tern --enable
hermes tern -q "Explain the current repository"
hermes tern -c
```

Use `/sessions` to switch chats, `/attach path` to include a local file, and `/quit` to exit.
Use `/steer`, `/queue` or `/interrupt` to choose how a running turn handles the next message.
Press `Alt+Up` to edit the oldest queued prompt or `Alt+Enter` to steer once with your
draft. With an empty draft, `Alt+Enter` uses the oldest queued text prompt. Use `Tab`
to complete a slash command, including a skill available in the active workspace.

Open `/model` or `/effort` to choose settings for the next turn. You can also type
`/model id --provider name` or `/effort high`. Press `Shift+Tab` to cycle supported
efforts, or use `/effort inherit` to follow your profile again. Add `--global` to
a model or effort command to also save the choice for new conversations.

Use `/theme` to preview Tern, Nous or Hermes skin colors. Press Enter to save or Esc
to cancel. In skin mode, `/skin slate` changes the profile's built-in skin. Use
`/reasoning hide` or `/reasoning show` to control the reasoning cards. Use
`/reasoning full` to start them expanded or `/reasoning clamp` to start them collapsed.
These display preferences live in `$HERMES_HOME/hermes-tern/settings.json`.

Set `enterprise_hosts` through `hermes plugins config hermes-tern` to allow links to a GitHub
Enterprise host.

Linked PRs and review guides update inside the pane. Select a link to visit the PR, or choose
**Open in Tern** to display it with the optional `prs` companion. Use `Alt+P` or `/prs` for
the whole list, or `/prs 17` for one PR. The companion uses your
GitHub CLI credentials. See [setup](after-install.md) for the install command.

## Background work

`/ps` (`Alt+J`) and `/agents` (`Alt+A`) show processes and delegated tasks. A process card displays recent output
and lets you stop a running command. A delegated task can receive your draft as guidance.

To graph a repeated measurement, choose **Chart redacted output with model** or enter
`/chart PROCESS_ID`. The ID is optional when only one process has output. This sends a redacted
sample of recent output to the chart model. The model chooses a measurement and the pane
plots it locally as new values arrive. Redaction can miss sensitive data. Only request a chart
when the output is suitable for that model.

Set `auxiliary.tern_charts` in `config.yaml` to select a chart model. The default follows
the profile’s auxiliary model selection. To automatically request charts for long-running jobs,
set `"jobCharts": true` in `$HERMES_HOME/hermes-tern/settings.json`. Set it to `false` to disable
charts. Without this preference each chart requires a user action.

## Building

The source lives in `apps/tern`. After installing the workspace dependencies, run
`bun --no-install apps/tern/build.ts` at the repository root to rebuild the bundled frontend.
Add `--check` to verify it without writing. See [PORTING.md](PORTING.md) for the plugin API changes.

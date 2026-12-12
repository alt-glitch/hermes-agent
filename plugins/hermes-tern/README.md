# hermes-tern

Hermes for [Tern](https://stencil.so/tern): the chat UI drawn natively by the Tern terminal. Adds `hermes tern`,
four tools that link the pull requests a session works on (shown beside the chat by Tern's `prs` plugin), and
the server side the Tern frontend calls.

The plugin includes a standalone Node frontend. Install it from the copy shipped with Hermes and run it
in a Tern pane. The first launch attaches to the current profile's gateway.

```sh
hermes plugins install hermes-tern --enable
hermes tern -q "Explain the current repository"
hermes tern -c
```

Use `/sessions` to switch chats, `/attach path` to include a local file, and `/quit` to exit.
Set `enterprise_hosts` through `hermes plugins config hermes-tern` to allow links to a GitHub
Enterprise host.

The source lives in `apps/tern`. After installing the workspace dependencies, run
`bun --no-install apps/tern/build.ts` at the repository root to rebuild the bundled frontend.
Add `--check` to verify it without writing. See [PORTING.md](PORTING.md) for the plugin API changes.

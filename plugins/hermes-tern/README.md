# hermes-tern

Hermes for [Tern](https://stencil.so/tern): the chat UI drawn natively by the Tern terminal. Adds `hermes tern`,
four tools that link the pull requests a session works on (shown beside the chat by Tern's `prs` plugin), and
the server side the Tern frontend calls.

This directory is the plugin ported to Hermes' plugin API 1, kept in the Hermes repository as a worked example
(`PORTING.md` says what changed). The frontend bundle (`frontend/dist/entry.js`) comes from the plugin's own
repository.

```sh
hermes plugins install <path or repository>
hermes plugins enable hermes-tern
hermes tern            # in a Tern pane
```

Setting: `enterprise_hosts`, the GitHub Enterprise hosts whose pull requests the agent may link
(`hermes plugins config hermes-tern`).

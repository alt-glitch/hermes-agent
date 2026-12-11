# `hermes setup` as `main` does it (data for the setup judges)

Each `<scenario>.txt` is one run of `main`'s `hermes setup` (or of a bare `hermes` on a home with no
provider) in a pseudo-terminal, 100 x 40, offline (`unshare -rn`: a network namespace with only
loopback), on a fresh `HERMES_HOME` with a fake `HOME`. Captured on 2026-12-11 from `main` 770108ef16
with `.venv/bin/python contracts/setup/capture.py` (scenarios and driver:
`tests/differential/test_services_setup_vs_main.py`, which replays the same answers through `main` and
the rewrite when `HERMES_MAIN` is set). These are data for the judges, not golden files of
`scripts/contracts/capture.py`.

A record holds: the answers (`wait` for a text, then `keys` / `type`), the exit code, the screen at each
answer (curses menus are drawn on the alternate screen, which the replay keeps apart as xterm does), the
terminal after exit (what stays on the primary screen), then the files left in the home: `config.yaml`,
`.env`, `auth.json` (`updated_at` as `<time>`), and the names of other files (times as `<time>`). The
home path reads `<HOME>`. `exit: -1` would mean the program was still asking when the answers ran out.

| Scenario | What |
|---|---|
| `first-esc` | new home, Esc at "How do you want to power Hermes?": "Setup cancelled. Remaining sections were not changed.", nothing written |
| `first-ctrlc` | the same with Ctrl+C: same words, exit 0 |
| `first-own-openrouter` | "Use my own API key": OpenRouter, key, first model, medium; recommended agent defaults, the primer, the shared-metrics offer (No) |
| `first-own-esc` | "my own key", Esc at the provider menu |
| `first-own-left` | "my own key", OpenRouter + key, Left at the model menu: "Returning to the previous choice in ..." and the provider menu again (key kept), Esc |
| `first-own-blank-key` | "my own key", OpenRouter, Enter at the key prompt: "Cancelled.", then the defaults, primer ("No model is set up yet") and offer |
| `first-own-ctrlc-key` | the same with Ctrl+C at the key prompt: `main` treats it as Enter ("Cancelled.") |
| `first-own-ctrlc-model` | interrupted at the model menu after the key was saved: `.env` keeps the key, no config |
| `rerun-after-ctrlc-model` | setup again on that home: an existing install (the key counts), the reconfigure wizard; keep the key, pick a model, Esc at the terminal |
| `first-free-offline` | "Free, start now" offline: the claim fails, "Set up a model another way:", then "my own key" and OpenRouter |
| `first-free-offline-esc` | the same, Esc at "Set up a model another way:" |
| `first-portal-offline` | "Sign in to Nous Portal" offline: the sign-in fails with `main`'s words, the primer says no model, the offer |
| `first-full-esc-messaging` | "Full setup": location, model (OpenRouter), keep the local terminal, Esc at the messaging platforms |
| `first-full-left-terminal` | "Full setup", Left at the terminal backend: "Returning to Model & Provider...", the key prompt again, Esc at the effort menu |
| `first-blank-finish` | "Blank Slate": model, keep the terminal, minimal baseline, finish now |
| `first-blank-walk` | "Blank Slate": walk through and decline each opt-in |
| `existing-esc` | configured home: banner, "Reconfigure", Esc at the provider menu |
| `existing-keep` | configured home: Enter through model and terminal, Esc at the messaging platforms |
| `existing-quick` | configured home, `--quick`: the missing tool keys and platforms checklists (none picked), summary, offer |
| `new-quick`, `new-reconfigure` | a new home with `--quick` / `--reconfigure`: "No existing configuration found — running first-time setup." then the chooser (Esc) |
| `non-interactive` | `--non-interactive`: the guidance text, exit 0 |
| `reset` | configured home, `--reset`: "Configuration reset to defaults.", the backup path, then the reconfigure wizard (the key still counts), Esc |
| `portal-offline` | `--portal` offline: the sign-in fails and `main` still prints "Portal setup complete." |
| `section-model-esc`, `section-model-openrouter` | `hermes setup model`: the section banner and the `hermes model` flow |
| `model-kimi-coding`, `model-kimi-moonshot` | `hermes model`, Kimi / Moonshot: a `sk-kimi-` key picks the Coding Plan endpoint, another key Moonshot's; the first model, medium |
| `model-stepfun-china` | `hermes model`, StepFun Step Plan: a key, the China region (its endpoint to `STEPFUN_BASE_URL`), the first model |
| `model-custom-local`, `model-custom-key` | `hermes model`, "Custom endpoint": a localhost URL without `/v1` (the hint, Enter adds it), no key, nothing answers, a typed model; and a remote URL with a key (to `.env` under the endpoint's variable), Chat Completions, `128k`, a display name |
| `section-terminal-*` | `hermes setup terminal`: Local, the highlighted "Keep current", Docker (no egress firewall), SSH (host, port 2222, no test), keep on a configured home |
| `section-agent`, `-invalid`, `-defaults` | `hermes setup agent`: iterations, tool progress, compression threshold; values that do not parse; Enter at each |
| `section-telemetry-yes`, `-no` | `hermes setup telemetry`: share or not |
| `section-tts-esc`, `section-gateway-esc`, `section-tools-esc` | the first screen of the TTS, messaging and tools sections, Esc |
| `chat-first-run-no` | `hermes` on a new home: "It looks like Hermes isn't configured yet", "Run setup now? [Y/n]" n: exit 1 |
| `chat-first-run-yes` | the same, Enter: the setup wizard, Esc at the chooser |

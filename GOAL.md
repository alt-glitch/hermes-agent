# Hermes v1.0 rewrite

Build the Hermes an experienced team would write today, knowing what years of real use and fixes have taught us. An existing user should be able to bring their home directory, open the new desktop app, and carry on working. A contributor reading the implementation should find an obvious, idiomatic example to follow for the next feature.

**The quality of the code is part of the product.** Humans and coding agents tend to repeat the patterns they find. Leave behind examples worth repeating. A feature still needs work if understanding its behavior requires tracing unrelated globals, inspecting strings or reconstructing a state machine from flags scattered across clients.

## How to make tradeoffs

1. **Protect users and their work.** Preserve their data, privacy, approvals, profile boundaries, prompt cache and in-scope capabilities. Recover the intent of ambiguous behavior from the original product and its history. Record intentional differences and prove what still works.
2. **Design for the next change.** Use the strongest relevant reference repositories as templates for package layout, control flow, data types and library use. Choose a straightforward implementation a maintainer of those projects would recognize. Keep established libraries when they solve the problem well.
3. **Make one coherent product.** Invest first in the core and Electron desktop. Define a session, turn, message, tool call, delegated task or process once in its owning subsystem. Give each client the facts it needs to present that same thing well.
4. **Keep it responsive and lean.** Measure the work users feel, especially long conversations, search, rendering, startup and recovery. Pursue large improvements where the design supports them. The original 100× speed and half-the-source targets are stretch goals. A simpler design can win with a slower microbenchmark. Explain material tradeoffs and address user-visible regressions.

For example, when a background command ends, its owner knows which session launched it, whether it exited, was interrupted or timed out, and where the output lives. Desktop can show a process panel, the terminal can update a row, a plugin can receive an event and the model can receive a notice. They all agree on the outcome, including after a reconnect. Nobody needs to parse another client's prose.

## What stays and what may change

- Existing homes and supported user workflows remain usable. Protect command behavior, on-disk contracts and tool schemas. Keep the bots plugin.
- **Portal is the only desktop layout required for v1.0.** Match the redesign on `main`, including the navigation rail, Chats panel, conversation tabs, composer and workspace. Retire Classic. Users with a saved Classic preference should open in Portal with their profiles, history, projects and other settings intact. Preserve in-scope workflows that previously depended on Classic.
- Author the implementation afresh. Continue the current rewrite and improve what already meets the brief. Reuse sound presentation markup, Tailwind classes, user-facing content, data and libraries where appropriate. Eliminate the old internal coupling.
- The rewritten desktop and core ship together. Their protocol can change. The plugin SDK can make a clean break with private imports. Ship working ports, including Hermes Tern.
- Bare interactive `hermes` opens one excellent terminal UI. Normal commands and automation keep working. The terminal can change substantially to improve the experience.
- Omit the deprecated web dashboard. Defer encrypted Matrix rooms, a documentation overhaul and CI redesign. Freeze ACP. Keep optional skill installation working without treating every bundled file as a separate milestone.

## The acceptance test in plain English

I can open a copy of my daily profile, find an old conversation, resume it, attach an image, approve a tool, delegate work, stop a process, restart Hermes and see the right history and outcomes everywhere. Other profiles stay untouched. I can read the code and point to the owner of each decision. The same standard applies across the rest of the shipped product.

Continue on `rewrite/first-principles`. Read [the work specification](WORK_SPEC.md) for the first task, reference code, scope and release evidence. This goal and that specification reflect the latest direction. Earlier plans, line budgets and performance mandates are historical wherever they conflict.

## Where to put the next effort

Prioritize closing missing workflows. Allocate roughly 60% to Desktop and its backend, 25% to missing features elsewhere and 15% to debt, verification infrastructure and performance. Test each feature as it lands. Work across independent areas in parallel on the integration branch. Keep decisions and checks local. The [release worklist](RELEASE.md) tracks user actions, outstanding gaps and the next order of work. Continue through the whole release.

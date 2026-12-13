# The operator's messages to the Codex (GPT 6.3 Astra) supervisor, 2026-12-12, verbatim

Context: after the Claude session hit its usage limit, the operator asked a Codex supervisor to audit the rewrite,
extract their prompts (now at `/home/dev/workspaces/hermes-agent/.hermes/rewrite-audit/prompts.md`, 88 inputs, and
`prompts.jsonl`), write `GOAL.md` and `WORK_SPEC.md`, and start a Codex rewrite thread that ran with 4, then 12,
then 6 workers and landed about 860 commits on `rewrite/first-principles` (last commit 2026-12-12 16:10 UTC). The
supervisor's audits are in `.hermes/rewrite-audit/` (HANDOFF.md, PROGRESS-2026-12-12.md, PROGRESS-2026-12-12-1245.md,
portal galleries). On 2026-12-13 the operator handed the work back to Claude: Claude orchestrates and talks to the
operator; other agents do the work.

The operator's own words, in order (supervisor replies omitted):

1. "can u check whats happening w th eproject, check the notes etc. also extract all of my prompts from claude codes
   json session etc or wrv to filly undertsand my goal here"
2. "can u extract,, from my prompts -- what i actually want and convert it into a goal doc -- i will say 100x speed
   up is ambitious but i think that model overindexed on it -- i want good clean idiomatic code w the reference repos
   as a template ... can u restate my goal in ur own words and make a proper spec of work? so that i can give to
   another agent to takeover"
3. "can u looki into the chat u spawned off, its work and gumme a deep update as to where things lie. i like numbers
   show menumebrs"
4. "just make sure that that agent gives me a full and proper v1.0 rewrite ykwimm.."
5. "can u gimme a prompt i can paste into that chat to steer it towards actually building out all the missing
   functionality esp desktop.. while still keeping the code quality bar high" (the supervisor wrote a steering prompt
   with a 60/25/15 desktop/other/debt split; later withdrawn by the operator, see 12)
6. On the LOC reduction partly being missing functionality: "how much of it". On 2,542 unmatched inventory rows:
   "its fine as long as its cooking i guess". On the inventory detector being imperfect: "i mean fair... i think the
   git log + intention decider to find what needs to exist and how --> convert and do rewrite is the way to do it
   right". On the quality checks: "do u think the checks/code health audit themselves could do improvment so as they
   dont get reward hacked/goodhart lawed"
7. "i would like to consume my limits a bit slower soo" (chose 6 workers plus the lead, down from 12)
8. "yoo... i think the desktop work is being worked on wrongly.. there was a huge desktop redesign on `main` but ion
   think thats being used..." / "check the desktop subagent's work and the screenshots its taking/using... those are
   all for like the older desktop version!" / (attaching a Portal screenshot) "this one the correct one i care about
   -- do NTO care about the older one it can die for all i care" -> Portal is the only desktop layout for v1.0;
   Classic is retired (existing users' data and preferences still migrate).
9. "Earlier video kind of useless because Claude wrote it" / "CLI work, specs done, specs, codebase design work, the
   UI work (if done), any like that could also be useful. Give me some numbers"
10. "do u think u can gimme vageu percentage bars for where and how things are" / "updates"
11. "Low-key, my desired prioritization is not fully desktop, but I want parity there. However, I also want parity
    everywhere else. I don't want weighted parity on each specific feature. I would say that all of the things I have
    spoken about are equally important, barring the things that I have ruled out. Essentially, just compress my
    instructions into a pointed set of rules. Semantically, which directions am I pointing you towards?"
12. "Figure out the allocations and also figure out messaging the other agent to properly work on making sure the
    regressions that you're talking about don't end up happening"

## The supervisor's compression the operator accepted (seven rules)

1. Rewrite Hermes from first principles: the codebase an excellent team would write today, knowing the original's
   history.
2. Complete product parity. Every in-scope capability is equally important (desktop, CLI, gateway, integrations,
   plugins, tools, everything). Sequencing is flexible; completeness is mandatory. No weighted parity: a complete
   desktop cannot compensate for an incomplete gateway.
3. Preserve intent, discard accidental complexity: study the original implementation, git history, fixes, tests and
   workflows; understand why before deciding how.
4. Code quality is a product requirement: clean, idiomatic, maintainable; reference repositories as templates; leave
   patterns worth repeating.
5. Preserve the product experience: existing users upgrade seamlessly with their data; desktop reproduces the Portal
   redesign; internals are free to change.
6. Prove correctness independently: real behaviour, historical edge cases, recovery, performance, compatibility;
   challenge the implementation and the evaluation; never optimise a metric at the expense of the objective.
7. Deliver a finished product: implementation, integration, verification, packaging, release readiness. Respect
   exclusions. Never silently reduce scope or call unfinished work complete.

Non-goals: Classic desktop and the web dashboard retired; encrypted Matrix rooms, CI redesign and documentation
overhaul deferred; ACP frozen; internal APIs, plugin SDK and terminal UI may be redesigned within compatibility
requirements; 100x speed and half the LOC are aspirations, not targets.

## Regression rules the supervisor added to WORK_SPEC.md at the operator's request

Reproduce before fixing (show the test catches the original defect); check every caller when a shared API changes;
cross-review changes to tests and quality thresholds; never weaken assertions or inflate baselines to pass; every
regression gets an owner, a reproduction and a verification record; release readiness is shown on one integrated
revision, not by individual passing retries.

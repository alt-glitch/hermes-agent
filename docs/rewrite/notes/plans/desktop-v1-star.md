# desktop-v1-star: the Star Map end to end

Worktree `/home/dev/workspaces/_refs/wt2/desktop-v1-star`, branch `rw/desktop-v1-star` (from 0906b3a564).

## Main's behaviour (agent/learning_graph.py, learning_mutations.py, web_routers/status.py, app/starmap)

Graph read (`GET /api/learning/graph`):
- roots: repo `skills/` (base) then `$HERMES_HOME/skills` (profile); first-seen name wins, so a home skill named
  like a bundled one counts as base and is left out.
- name = frontmatter `name` else dir name; category = `category` or `metadata.hermes.category`, else the
  directory above the skill dir (a top-level home skill gets "skills"); timestamp = first usage key of
  last_activity_at, last_used_at, last_viewed_at, last_patched_at, created_at (epoch/ISO), else SKILL.md mtime.
- external: a SKILL.md resolving under skills.external_dirs (or a trusted project dir) is "external" and never
  a milestone, even when used (#108032, c13232e90c); the source must not leak to the next skill in the root.
- learned = not base, not external, created_by in {agent, learn} or use_count > 0 (a /learn skill shows before
  its first use; a hand-written unused skill does not).
- `.hermes-dist` swap leftovers are not a second copy (EXCLUDED dirs).
- skill edges: related_skills (top level or metadata.hermes; "[a, b]" string tolerated), both ends learned,
  no self loops, undirected (min,max), first-seen order.
- memory cards: MEMORY.md (source memory) then USER.md (source profile), parsed as the memory store parses
  (utf-8-sig, split on "\n§\n", strip, drop empty, keep repeats); a BOM is not part of the title; timestamp =
  int(mtime) + entry index; title = first line minus leading "# ", 80 chars + "…"; body = first 1200 chars;
  fingerprint = sha256(stripped entry)[:12] of the WHOLE entry.
- memory node id `memory:<source>:<global index>:<fingerprint>` (dc26603846).
- memory->skill edges: top 4 skills per card by score (6 if name in text, + shared tokens >= 3 chars),
  ties by name.
- clusters: Counter of categories, then "memory" = card count; sorted by count desc (stable).
- stats: density_stats + memory_nodes, memory_skill_edges, learned_skills.

Mutations (`GET/PUT/DELETE /api/learning/node`):
- detail: memory -> the entry text, label = first line[:80]; skill -> full SKILL.md.
- delete: skill -> archive (pinned refused: "unpin it first"); memory -> remove under the memory lock.
- edit: skill -> rewrite SKILL.md (validated); memory -> replace entry; empty body refused ("use delete");
  over the char limit refused ("Shorten"); delete never limit-checked.
- memory writes: under the store's lock, re-read, the entry resolved INSIDE the lock by fingerprint; a gone
  entry is "stale — refresh the graph" and never falls back to the index (#119668); a concurrent memory tool
  add survives; drift (an entry larger than the limit) refuses an edit with a .bak snapshot, a delete that
  keeps that entry goes through; unreadable file refused unchanged; legacy 3-part ids resolve by position.
- writes honour the profile the desktop scoped them to (0ef09aed76): in the rewrite each profile has its own
  backend, so the call's backend is the scope.

Renderer:
- empty graph -> empty state (title/desc/lightbulb) unless the map is an imported one.
- tooltip/body lookup keys memory cards by `memory:<src>:<i>` AND the fingerprinted id (c633cd87c5).
- dark-mode line alpha 0.24, ring outline alpha 0.06 (c6ba4b229e).
- node menu: Radix dropdown anchored at the click point, stays inside the viewport (99979c3be2); Edit keeps
  the menu open while the content loads.
- Space toggles playback, except in inputs/buttons/contentEditable, defaultPrevented, or inside a menu
  (fedaad0cc4).
- share code: HML + base64url(version 3, fnv16 checksum, deflate level 9 body); createdBy 'learn' survives
  (d735097376); decoded graph: ids s<i> / memory:<src>:<i>, memory [], imported marker.
- a profile switch closes open edit/delete dialogs; a stale load never publishes under another scope
  (91429bee05) -> the rewrite's latest-wins Resource scoped per profile.
- loop keeps animating without focus, pauses when hidden (9e8c1569b6).
- timeline: sqrt-scaled star counts, 2px floor, triangular vertical bias (c0b308e1fe).

## Plan / status (head: see git log rw/desktop-v1-star)
- [x] d3-force 3.0.0, @types/d3-force 3.0.10, fflate 0.8.3 (main's versions) in apps/desktop/src/package.json + lockfile
- [x] src/hermes/tools/knowledge/journey/{types,graph,node}.py (graph + mutations); memory handler's drift guard and
      char limit made public (`guard`, `char_limit`) instead of copied
- [x] rpc: starmap_types.py (wire shapes, tagged node union), handlers/starmap.py, methods learning.graph/node/edit/delete,
      contract regenerated; methods.py stays cheap to import (types live in rpc, not under hermes.tools)
- [x] renderer: starmap/{starmap-page,star-map,layout,paint,palette,geometry,time-axis,labels,timeline,node-menu,
      share-code,share-controls,playback,graph}.ts(x) + starmap.css
- [x] tests: tests/integration/test_rpc_starmap.py (17), tests/differential/test_starmap_vs_main.py (2, equal to main),
      apps/desktop/src/tests/property/starmap.prop.test.ts (9), apps/desktop/src/tests/e2e/starmap.e2e.test.ts (2)
- [x] judge routes-portal/starmap: base 0906b3a564 = 0.117 % (shell chrome: status bar, close X), head = 0.117 %,
      actual PNG byte-identical to base's. The fake wire answers learning.graph 'unsupported' -> empty state.
- [x] fix replays red: dc26603846 (stale fallback), c13232e90c (external mounts), drift guard, replace cap,
      c633cd87c5 (card ids), d735097376 (learn author), fedaad0cc4 (menu Space)

## Found in main
- share-code reader skips the 12 time bits when every stamp is equal (writer always writes them): such a map
  misreads every node after the first and loses its edges. Fixed in our reader; codes unchanged.

## Left / notes
- judge fake-wire (apps/desktop/src/judge/fake-wire.ts, not mine) has no `learning.graph`; one case returning
  main's recorded empty graph would let the judge exercise the real read path.
- main's PageLoader (rose-curve Loader) has no port; the loading state is an empty status region.
- no coverage tool in the venv (pytest-cov/coverage absent): branch coverage not measured.

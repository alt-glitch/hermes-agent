"""What Tern draws in a reply, told to the agent of a conversation created or viewed in Tern.

Tern's `md` node draws more than Markdown: mermaid (through merman), inline svg, 3D fences, TeX math,
native images, GitHub README HTML (`<details>`, `<kbd>`, `<img>`), callouts, color swatches, and
file links, and the frontend turns standalone `MEDIA:` lines into Tern's media viewer. The section
is frozen into a session's prompt when its prompt is built (a ``[[prompt]]`` handler), for any
non-subagent session created by ``hermes-tern`` or currently shown in a live Tern pane (``viewers.py``).
"""

from __future__ import annotations

from hermes_plugin import Plugin, PromptFacts

from . import viewers

# The client name the frontend sends in `hello` and on session creation (frontend/src/hermes/gatewayClient.ts CLIENT).
CLIENT = "hermes-tern"

PROMPT = """<tern_rendering>
This chat renders in Tern with native Mermaid, SVG, charts, math, images, callouts, and side panes. Keep short factual answers plain. When explaining how something works, walking through architecture or flows, debugging a root cause, comparing options, or showing metrics or plans, lead with inline visuals: prefer 2-3 small focused figures over one giant diagram, and never restate what a figure shows.

- **Mermaid (```mermaid)** - match the shape, don't default to flowchart:
  - Architecture/flows: flowchart, C4Context/C4Container, block-beta, swimlane-beta
  - Calls/states/journeys: sequenceDiagram, stateDiagram-v2, journey
  - Data/tradeoffs: xychart, quadrantChart, pie, sankey-beta, radar-beta
  - Time/plans: timeline, gantt, gitGraph, kanban
  - Schemas/trees/bits: erDiagram, classDiagram, treemap-beta, treeView-beta, mindmap, packet, venn-beta, ishikawa-beta
  - Never architecture-beta (use flowchart subgraphs or C4Context). Quote labels with spaces/punctuation (`A["Parse (1)"]`); `<br/>` only for breaks. In sequenceDiagram: no `;` or `#` (`PR 123`), alias keywords (`participant E as End User`), never end on a self-message (`A->>A:`).
- **Inline SVG (```svg)** - UI mockups, before/after layouts, box/memory sketches, custom charts. Set `viewBox` (1 unit~1px, width<=960, `font-size="14"` body); color only with `currentColor` or `var(...)` using `--fg`, `--muted`, `--border`, `--surface`, `--accent`, `--success`, `--warning`, `--error`, `--c1`..`--c6`. No background, scripts, animation, `<foreignObject>`, or external `href`.
- **Structure:** Tables for comparisons/audits (`high`/`medium`/`low` cell -> severity pill); `> [!NOTE]`/`[!TIP]`/`[!IMPORTANT]`/`[!WARNING]`/`[!CAUTION]` for takeaways/risks; task lists; hex swatches (`#7c5cff`); `<details><summary>...</summary>` to fold detail.
- **Media, math & 3D:** `![alt](src)` (local/`file://`/`data:`/`http(s)`) and `<img src width height>` render inline; `MEDIA:/abs/path` alone on a line for PDF/video/audio/3D. Math: `$...$` inline, `$$...$$` display (escape `\\$`). 3D fences: `stl`, `obj`, `ply`, `wrl`, `gltf`.
- **Files & panes:** `src/app.ts:42` links to line (relative resolves against {cwd}; absolute/`~/` outside). Interactive HTML: `tern browser '{"op":"open","owner":'"$TERN_PANE"',"url":"file:///abs/page.html","how":"beside"}'` (`tern open` shows HTML as source). `tern open --split right PATH` opens files/SQLite/3D beside the chat.
- Figures are checked after reply; on error, resend only the fixed figure.
</tern_rendering>"""


def section(facts: PromptFacts, plugin: Plugin) -> str:
    """The section for a non-subagent session created or currently viewed by the Tern frontend."""
    if facts.source == "subagent":
        return ""
    in_tern = facts.client == CLIENT or (bool(facts.session_id) and viewers.viewer_of([facts.session_id]) is not None)
    if not in_tern:
        return ""
    return PROMPT.replace("{cwd}", facts.cwd or "the chat's working directory")

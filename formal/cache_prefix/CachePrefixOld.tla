--------------------------- MODULE CachePrefixOld ---------------------------
(***************************************************************************)
(* Prompt-cache prefix, OLD design (hermes-baseline 770108ef16).           *)
(*                                                                         *)
(* The request prefix is tools[] then the system prompt. The old code      *)
(* rebuilds tools[] from live state at every turn start                    *)
(* (agent/turn_context.py:_refresh_mcp_tools_between_turns ->              *)
(* agent/tool_snapshot.py:refresh_agent_mcp_tools, preserve_prefix=True)   *)
(* and on every prompt restore (restore_agent_tool_prefix), then "holds"   *)
(* bytes with merge rules. The system prompt is cached on the agent and    *)
(* persisted to the session row.                                           *)
(*                                                                         *)
(* Tool names:                                                             *)
(*   "c"   the always-on core tools (read_file, write_file, patch, ...)    *)
(*   "t"   a core tool behind a check_fn (browser_cdp: a CDP URL is set)   *)
(*   "s"   the Tool Search bridge (tool_search, tool_describe, tool_call); *)
(*         assemble_tool_defs adds it once any tool defers, and the one    *)
(*         MCP server's tool always defers, so it never sits in tools[]    *)
(*   "msg" message_agent, injected by the Bot Chat gate, never registered  *)
(***************************************************************************)
EXTENDS Naturals, Sequences

CONSTANTS
    Events,        \* names of the events this run may fire
    McpAtStart,    \* possible: is the MCP server connected before the session's agent is built?
    BotInstall,    \* possible: is the session a Bot Chat on a Bot-Mode-managed install?
    MaxRequests,   \* requests in one behavior
    MaxEvents      \* events in one behavior (any kinds, any order)

VARIABLES
    mcpUp,     \* the MCP server has registered its tool in this process (has_registered_mcp_tools)
    gen,       \* registry._generation of this process (bumped by every register/deregister)
    verdict,   \* the check_fn verdict of "t" (TTL-cached, process-wide)
    bot,       \* Bot-Mode-managed install whose session was created as the canonical Bot Chat
    titleOk,   \* _session_title(agent) reads "Bot Chat" right now
    tools,     \* agent.tools: what the next request sends as tools[]
    pubGen,    \* agent._tool_snapshot_generation
    pinGen,    \* _PINNED_SNAPSHOTS entry of this process for the session (0: none; generations start at 1)
    prompt,    \* agent._cached_system_prompt
    memSnap,   \* MemoryStore._system_prompt_snapshot (memory revision it was loaded at)
    dbPrompt,  \* sessions.system_prompt
    dbPin,     \* sessions.tool_names (the tools[] pin)
    mem,       \* MEMORY.md revision on disk
    skills,    \* skills-on-disk revision
    route,     \* "primary" | "fallback" (failover) | "switched" (/model)
    history,   \* the conversation has at least one turn
    resets,    \* documented resets so far: compression, /reload mcp, /model, failover, primary restore
    last, cur, \* the previous and the latest request: [ok, resets, sys, tools]
    reqs,      \* requests sent
    fired      \* times each event has fired

vars == <<mcpUp, gen, verdict, bot, titleOk, tools, pubGen, pinGen, prompt, memSnap,
          dbPrompt, dbPin, mem, skills, route, history, resets, last, cur, reqs, fired>>

AllEvents == {"McpConnects", "McpListChanged", "CheckFnFlips", "TitleChanges",
              "MemoryWritten", "SkillInstalled", "Undo", "ModelSwitch", "Failover",
              "Restart", "Compress", "ReloadMcp"}
Limit(e) == IF e \in {"CheckFnFlips", "TitleChanges"} THEN 2 ELSE 1
Total == fired["McpConnects"] + fired["McpListChanged"] + fired["CheckFnFlips"] + fired["TitleChanges"]
         + fired["MemoryWritten"] + fired["SkillInstalled"] + fired["Undo"] + fired["ModelSwitch"]
         + fired["Failover"] + fired["Restart"] + fired["Compress"] + fired["ReloadMcp"]
Can(e) == e \in Events /\ fired[e] < Limit(e) /\ reqs < MaxRequests /\ Total < MaxEvents
Fire(e) == fired' = [fired EXCEPT ![e] = @ + 1]

ToolNames == {"c", "t", "s", "msg"}
Routes == {"primary", "fallback", "switched"}
NoPrompt == [ok |-> FALSE, mem |-> 0, skills |-> 0, route |-> "primary", bot |-> FALSE]
NoReq == [ok |-> FALSE, resets |-> 0, sys |-> NoPrompt, tools |-> <<>>]

Range(s) == {s[i] : i \in DOMAIN s}
Opt(c, x) == IF c THEN <<x>> ELSE <<>>

\* tools/message_agent_tool.py:message_agent_authorized: re-reads the session title every rebuild
Authorized == bot /\ titleOk
Registered == {"c", "t"} \cup (IF mcpUp THEN {"m"} ELSE {})
\* agent_init / get_tool_definitions + assemble_tool_defs: visible tools, then the bridge if anything defers
InitBuild(up, v) == <<"c">> \o Opt(v, "t") \o Opt(up, "s")
\* refresh_agent_mcp_tools: fresh build, then _reinject_authorized_dynamic_tools appends message_agent
Fresh == InitBuild(mcpUp, verdict) \o Opt(Authorized, "msg")
\* _reinject_authorized_dynamic_tools on an already merged list: scrub, re-add at the tail if authorized
Reinject(s) == SelectSeq(s, LAMBDA x: x # "msg") \o Opt(Authorized, "msg")

\* _merge_preserving_prefix: a sent name keeps its slot if fresh, a bridge, or still registered;
\* fresh names append unless held (held = what only a check_fn flip can bring in)
Merge(live, fresh, held) ==
    SelectSeq(live, LAMBDA x: x \in Range(fresh) \/ x = "s" \/ x \in Registered)
      \o SelectSeq(fresh, LAMBDA x: x \notin Range(live) /\ x \notin held)
\* _publish_tool_snapshot: frozen only when the registry generation did not move since the last publish
Held == IF gen = pubGen THEN Registered \cup {"s"} ELSE {}

\* restore_agent_tool_prefix(pin) onto a freshly built list (fresh agent, or a /undo in this process)
RestorePin(pin, fresh) ==
    LET here    == pinGen # 0                                    \* _pin_restore_held: pinned here?
        held    == IF here /\ pinGen = gen THEN Registered \cup {"s"} ELSE {}
        carried == {d \in Range(pin) : d \notin Range(fresh) /\ (d \in Registered \/ (here /\ d = "s"))}
        kept    == SelectSeq(pin, LAMBDA d: d \in Range(fresh) \/ d \in carried)
    IN  Reinject(kept \o SelectSeq(fresh, LAMBDA d: d \notin Range(kept) /\ d \notin held))

\* agent/system_prompt.py:build_system_prompt (date-only clock: same day, same bytes)
Build(r) == [ok |-> TRUE, mem |-> memSnap, skills |-> skills, route |-> r, bot |-> Authorized]

Send(rs, sys, ts) ==
    /\ last' = cur
    /\ cur' = [ok |-> TRUE, resets |-> rs, sys |-> sys, tools |-> ts]
    /\ reqs' = reqs + 1

Init ==
    /\ mcpUp \in McpAtStart
    /\ gen = 1
    /\ verdict \in BOOLEAN
    /\ bot \in BotInstall
    /\ titleOk = TRUE
    /\ tools = InitBuild(mcpUp, verdict)
    /\ pubGen = 1
    /\ pinGen = 0
    /\ prompt = NoPrompt
    /\ memSnap = 0
    /\ dbPrompt = NoPrompt
    /\ dbPin = <<>>
    /\ mem = 0
    /\ skills = 0
    /\ route = "primary"
    /\ history = FALSE
    /\ resets = 0
    /\ last = NoReq
    /\ cur = NoReq
    /\ reqs = 0
    /\ fired = [e \in AllEvents |-> 0]

(* One user turn: agent/turn_context.py:build_turn_context, then the API call. *)
RequestSent ==
    /\ reqs < MaxRequests
    /\ LET back   == route = "fallback"                 \* _restore_primary_runtime at turn start
           r0     == IF back THEN "primary" ELSE route
           p0     == IF back /\ prompt.ok THEN [prompt EXCEPT !.route = "primary"] ELSE prompt
           rs0    == IF back THEN resets + 1 ELSE resets
           \* _refresh_mcp_tools_between_turns: only when an MCP server has registered tools
           t1     == IF mcpUp THEN Merge(tools, Fresh, Held) ELSE tools
           pub1   == mcpUp /\ Range(t1) # Range(tools)
           pin1   == IF pub1 THEN t1 ELSE dbPin
           \* _restore_or_build_system_prompt runs when no prompt is cached
           need   == ~p0.ok
           doPin  == need /\ history /\ pin1 # <<>>     \* _restore_pinned_tools
           t2     == IF doPin THEN RestorePin(pin1, t1) ELSE t1
           pin2   == IF doPin /\ t2 # pin1 THEN t2 ELSE pin1
           reuse  == need /\ history /\ dbPrompt.ok /\ dbPrompt.route = r0  \* _stored_prompt_matches_runtime
           build  == need /\ ~reuse
           p2     == IF ~need THEN p0 ELSE IF reuse THEN dbPrompt ELSE Build(r0)
           pin3   == IF build THEN t2 ELSE pin2           \* _persist_system_prompt(persist_tools=True)
           \* ensure_message_agent_tool: appended after the pin was written
           t3     == IF "msg" \notin Range(t2) /\ Authorized THEN Append(t2, "msg") ELSE t2
           pg1    == IF mcpUp THEN gen ELSE pubGen
       IN  /\ route' = r0
           /\ resets' = rs0
           /\ tools' = t3
           /\ pubGen' = pg1
           /\ prompt' = p2
           /\ dbPrompt' = IF build THEN p2 ELSE dbPrompt
           /\ dbPin' = pin3
           /\ pinGen' = IF pin3 # dbPin \/ build \/ pub1 THEN pg1 ELSE pinGen
           /\ Send(rs0, p2, t3)
    /\ history' = TRUE
    /\ UNCHANGED <<mcpUp, gen, verdict, bot, titleOk, memSnap, mem, skills, fired>>

(* A slow MCP server finishes connecting after the session started. *)
McpServerConnects ==
    /\ Can("McpConnects") /\ ~mcpUp
    /\ mcpUp' = TRUE /\ gen' = gen + 1 /\ Fire("McpConnects")
    /\ UNCHANGED <<verdict, bot, titleOk, tools, pubGen, pinGen, prompt, memSnap, dbPrompt, dbPin,
                   mem, skills, route, history, resets, last, cur, reqs>>

(* notifications/tools/list_changed: MCPServerTask._refresh_tools re-registers (no name change). *)
McpSendsListChanged ==
    /\ Can("McpListChanged") /\ mcpUp
    /\ gen' = gen + 1 /\ Fire("McpListChanged")
    /\ UNCHANGED <<mcpUp, verdict, bot, titleOk, tools, pubGen, pinGen, prompt, memSnap, dbPrompt, dbPin,
                   mem, skills, route, history, resets, last, cur, reqs>>

(* A check_fn verdict flips (a CDP URL appears in .env and `/reload` loads it). *)
CheckFnFlips ==
    /\ Can("CheckFnFlips")
    /\ verdict' = ~verdict /\ Fire("CheckFnFlips")
    /\ UNCHANGED <<mcpUp, gen, bot, titleOk, tools, pubGen, pinGen, prompt, memSnap, dbPrompt, dbPin,
                   mem, skills, route, history, resets, last, cur, reqs>>

(* The session title the gate reads changes (`hermes sessions rename`, or a failed title read). *)
SessionTitleChanges ==
    /\ Can("TitleChanges") /\ bot
    /\ titleOk' = ~titleOk /\ Fire("TitleChanges")
    /\ UNCHANGED <<mcpUp, gen, verdict, bot, tools, pubGen, pinGen, prompt, memSnap, dbPrompt, dbPin,
                   mem, skills, route, history, resets, last, cur, reqs>>

(* The memory tool writes MEMORY.md; the prompt keeps its load-time snapshot. *)
MemoryWritten ==
    /\ Can("MemoryWritten")
    /\ mem' = mem + 1 /\ Fire("MemoryWritten")
    /\ UNCHANGED <<mcpUp, gen, verdict, bot, titleOk, tools, pubGen, pinGen, prompt, memSnap, dbPrompt,
                   dbPin, skills, route, history, resets, last, cur, reqs>>

(* A skill is installed; the next turn gets a skills-index note in its user message. *)
SkillInstalled ==
    /\ Can("SkillInstalled")
    /\ skills' = skills + 1 /\ Fire("SkillInstalled")
    /\ UNCHANGED <<mcpUp, gen, verdict, bot, titleOk, tools, pubGen, pinGen, prompt, memSnap, dbPrompt,
                   dbPin, mem, route, history, resets, last, cur, reqs>>

(* /undo of the last turn (earlier turns remain): invalidate_system_prompt reloads memory. *)
UserUndoes ==
    /\ Can("Undo") /\ history
    /\ prompt' = NoPrompt /\ memSnap' = mem /\ Fire("Undo")
    /\ UNCHANGED <<mcpUp, gen, verdict, bot, titleOk, tools, pubGen, pinGen, dbPrompt, dbPin,
                   mem, skills, route, history, resets, last, cur, reqs>>

(* /model: documented prompt-cache reset (the cache is keyed by model). *)
UserSwitchesModel ==
    /\ Can("ModelSwitch") /\ route = "primary"
    /\ route' = "switched" /\ prompt' = NoPrompt /\ resets' = resets + 1 /\ Fire("ModelSwitch")
    /\ UNCHANGED <<mcpUp, gen, verdict, bot, titleOk, tools, pubGen, pinGen, memSnap, dbPrompt, dbPin,
                   mem, skills, history, last, cur, reqs>>

(* Failover: documented reset. The retry goes to the fallback with the identity lines rewritten. *)
ProviderFailsOver ==
    /\ Can("Failover") /\ route = "primary" /\ prompt.ok
    /\ route' = "fallback" /\ resets' = resets + 1 /\ Fire("Failover")
    /\ prompt' = [prompt EXCEPT !.route = "fallback"]
    /\ Send(resets + 1, [prompt EXCEPT !.route = "fallback"], tools)
    /\ UNCHANGED <<mcpUp, gen, verdict, bot, titleOk, tools, pubGen, pinGen, memSnap, dbPrompt, dbPin,
                   mem, skills, history>>

(* The process restarts and resumes the session; the MCP server may connect before the first turn or late. *)
ProcessRestarts ==
    /\ Can("Restart") /\ history /\ route # "fallback"
    /\ \E up \in BOOLEAN :
         /\ mcpUp' = up
         /\ tools' = InitBuild(up, verdict)
    /\ gen' = 1 /\ pubGen' = 1 /\ pinGen' = 0
    /\ prompt' = NoPrompt /\ memSnap' = mem /\ Fire("Restart")
    /\ UNCHANGED <<verdict, bot, titleOk, dbPrompt, dbPin, mem, skills, route, history, resets,
                   last, cur, reqs>>

(* Context compression: the reset the invariant is about; prompt and tools rebuilt and persisted. *)
ContextCompressed ==
    /\ Can("Compress") /\ history
    /\ resets' = resets + 1 /\ memSnap' = mem /\ Fire("Compress")
    /\ prompt' = [ok |-> TRUE, mem |-> mem, skills |-> skills, route |-> route, bot |-> Authorized]
    /\ dbPrompt' = prompt'
    /\ tools' = Fresh /\ dbPin' = Fresh /\ pubGen' = gen /\ pinGen' = gen
    /\ UNCHANGED <<mcpUp, gen, verdict, bot, titleOk, mem, skills, route, history, last, cur, reqs>>

(* /reload mcp: documented reset (asks first: it invalidates the prompt cache). *)
UserReloadsMcp ==
    /\ Can("ReloadMcp")
    /\ resets' = resets + 1 /\ Fire("ReloadMcp")
    /\ tools' = Fresh /\ dbPin' = Fresh /\ pubGen' = gen /\ pinGen' = gen
    /\ UNCHANGED <<mcpUp, gen, verdict, bot, titleOk, prompt, memSnap, dbPrompt, mem, skills, route,
                   history, last, cur, reqs>>

Finished == reqs = MaxRequests /\ UNCHANGED vars

Next ==
    \/ RequestSent
    \/ McpServerConnects
    \/ SessionTitleChanges
    \/ CheckFnFlips
    \/ McpSendsListChanged
    \/ ProcessRestarts
    \/ MemoryWritten
    \/ SkillInstalled
    \/ UserUndoes
    \/ UserSwitchesModel
    \/ ProviderFailsOver
    \/ ContextCompressed
    \/ UserReloadsMcp
    \/ Finished

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
PromptVals == [ok : BOOLEAN, mem : 0..1, skills : 0..1, route : Routes, bot : BOOLEAN]
ReqVals == [ok : BOOLEAN, resets : Nat, sys : PromptVals, tools : Seq(ToolNames)]

TypeOK ==
    /\ mcpUp \in BOOLEAN /\ verdict \in BOOLEAN /\ bot \in BOOLEAN /\ titleOk \in BOOLEAN
    /\ gen \in Nat /\ pubGen \in Nat /\ pinGen \in Nat
    /\ tools \in Seq(ToolNames) /\ dbPin \in Seq(ToolNames)
    /\ prompt \in PromptVals /\ dbPrompt \in PromptVals
    /\ memSnap \in 0..1 /\ mem \in 0..1 /\ skills \in 0..1
    /\ route \in Routes /\ history \in BOOLEAN /\ resets \in Nat
    /\ last \in ReqVals /\ cur \in ReqVals /\ reqs \in 0..MaxRequests
    /\ fired \in [AllEvents -> 0..2]

(* Between two consecutive requests with no documented reset in between, tools[] and the
   system prompt are byte-identical. *)
PrefixStable ==
    (last.ok /\ cur.ok /\ last.resets = cur.resets) =>
        (last.sys = cur.sys /\ last.tools = cur.tools)

(* Every tool the session may call right now can be called on the next request: it is in
   tools[], or tool_call dispatches it through the bridge (old: deferrable MCP tools only). *)
Available == (IF verdict THEN {"t"} ELSE {}) \cup (IF mcpUp THEN {"m"} ELSE {})
               \cup (IF Authorized THEN {"msg"} ELSE {})
ViaBridge(x) == x = "m" /\ "s" \in Range(tools)
LateToolReachable == history => \A x \in Available : x \in Range(tools) \/ ViaBridge(x)
=============================================================================

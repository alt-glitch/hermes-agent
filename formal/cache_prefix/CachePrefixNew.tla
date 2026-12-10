--------------------------- MODULE CachePrefixNew ---------------------------
(***************************************************************************)
(* Prompt-cache prefix, NEW design (ARCHITECTURE.md layers 2 and 3).       *)
(*                                                                         *)
(* The session owns its request prefix as two values:                      *)
(*   ToolSurface    the tools[] array, pinned by the conversation's first  *)
(*                  request and persisted with the session;                *)
(*   PromptSnapshot the system prompt, built once, persisted, restored     *)
(*                  byte for byte.                                         *)
(* Only a compression or a documented explicit reset (/reload mcp, /model, *)
(* failover and the primary's return) replaces them. A tool that appears   *)
(* later is reachable through the pinned tool_search bridge and joins the  *)
(* surface at the next reset; per-turn context (memory writes, the skills  *)
(* delta, newly reachable tools) rides in the newest user message.         *)
(*                                                                         *)
(* Same tool names, events, bounds and invariants as CachePrefixOld.       *)
(***************************************************************************)
EXTENDS Naturals, Sequences

CONSTANTS Events, McpAtStart, BotInstall, MaxRequests, MaxEvents

VARIABLES
    mcpUp,     \* the MCP server's tool is in the live catalog
    verdict,   \* the check_fn verdict of "t"
    bot,       \* the session was created as a Bot Chat (session kind, parsed once)
    titleOk,   \* the session title still reads "Bot Chat" (display only)
    surface,   \* ToolSurface: tools[] of every request (<<>> until the first request pins it)
    snapshot,  \* PromptSnapshot: the system prompt of every request
    pending,   \* per-turn notes the next user message carries
    mem, skills, route, history, resets, last, cur, reqs, fired

vars == <<mcpUp, verdict, bot, titleOk, surface, snapshot, pending, mem, skills, route,
          history, resets, last, cur, reqs, fired>>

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
Notes == {"tools", "memory", "skills"}
NoPrompt == [ok |-> FALSE, mem |-> 0, skills |-> 0, route |-> "primary", bot |-> FALSE]
NoReq == [ok |-> FALSE, resets |-> 0, sys |-> NoPrompt, tools |-> <<>>]

Range(s) == {s[i] : i \in DOMAIN s}
Opt(c, x) == IF c THEN <<x>> ELSE <<>>

\* The gate is the session kind, fixed at creation; a rename never moves the surface.
Authorized == bot
\* ToolSurface.pin(): the bridge is always pinned, so anything that appears later stays reachable.
PinSurface == <<"c">> \o Opt(verdict, "t") \o <<"s">> \o Opt(Authorized, "msg")
\* PromptSnapshot.build(): stable inputs only; per-turn context is not part of it.
Build(r) == [ok |-> TRUE, mem |-> mem, skills |-> skills, route |-> r, bot |-> Authorized]

Send(rs, sys, ts) ==
    /\ last' = cur
    /\ cur' = [ok |-> TRUE, resets |-> rs, sys |-> sys, tools |-> ts]
    /\ reqs' = reqs + 1

Init ==
    /\ mcpUp \in McpAtStart
    /\ verdict \in BOOLEAN
    /\ bot \in BotInstall
    /\ titleOk = TRUE
    /\ surface = <<>>
    /\ snapshot = NoPrompt
    /\ pending = {}
    /\ mem = 0
    /\ skills = 0
    /\ route = "primary"
    /\ history = FALSE
    /\ resets = 0
    /\ last = NoReq
    /\ cur = NoReq
    /\ reqs = 0
    /\ fired = [e \in AllEvents |-> 0]

(* One user turn: send the session's prefix as stored; notes ride in the user message. *)
RequestSent ==
    /\ reqs < MaxRequests
    /\ LET back == route = "fallback"                       \* the primary returns at turn start
           r0   == IF back THEN "primary" ELSE route
           rs0  == IF back THEN resets + 1 ELSE resets
           first == ~snapshot.ok                            \* the conversation's first request pins both
           sys  == IF first THEN Build(r0) ELSE IF back THEN [snapshot EXCEPT !.route = "primary"] ELSE snapshot
           ts   == IF first THEN PinSurface ELSE surface
       IN  /\ route' = r0 /\ resets' = rs0
           /\ snapshot' = sys /\ surface' = ts
           /\ Send(rs0, sys, ts)
    /\ pending' = {}
    /\ history' = TRUE
    /\ UNCHANGED <<mcpUp, verdict, bot, titleOk, mem, skills, fired>>

(* A slow MCP server connects: its tool joins the catalog tool_search reads. *)
McpServerConnects ==
    /\ Can("McpConnects") /\ ~mcpUp
    /\ mcpUp' = TRUE /\ pending' = pending \cup {"tools"} /\ Fire("McpConnects")
    /\ UNCHANGED <<verdict, bot, titleOk, surface, snapshot, mem, skills, route, history, resets, last, cur, reqs>>

(* notifications/tools/list_changed: the catalog is re-read; the surface is not. *)
McpSendsListChanged ==
    /\ Can("McpListChanged") /\ mcpUp
    /\ pending' = pending \cup {"tools"} /\ Fire("McpListChanged")
    /\ UNCHANGED <<mcpUp, verdict, bot, titleOk, surface, snapshot, mem, skills, route, history, resets, last, cur, reqs>>

(* A check_fn verdict flips: availability for dispatch and the catalog; the surface keeps its bytes. *)
CheckFnFlips ==
    /\ Can("CheckFnFlips")
    /\ verdict' = ~verdict /\ pending' = pending \cup {"tools"} /\ Fire("CheckFnFlips")
    /\ UNCHANGED <<mcpUp, bot, titleOk, surface, snapshot, mem, skills, route, history, resets, last, cur, reqs>>

(* The session is renamed: the session kind (and so message_agent) is unchanged. *)
SessionTitleChanges ==
    /\ Can("TitleChanges") /\ bot
    /\ titleOk' = ~titleOk /\ Fire("TitleChanges")
    /\ UNCHANGED <<mcpUp, verdict, bot, surface, snapshot, pending, mem, skills, route, history, resets, last, cur, reqs>>

MemoryWritten ==
    /\ Can("MemoryWritten")
    /\ mem' = mem + 1 /\ pending' = pending \cup {"memory"} /\ Fire("MemoryWritten")
    /\ UNCHANGED <<mcpUp, verdict, bot, titleOk, surface, snapshot, skills, route, history, resets, last, cur, reqs>>

SkillInstalled ==
    /\ Can("SkillInstalled")
    /\ skills' = skills + 1 /\ pending' = pending \cup {"skills"} /\ Fire("SkillInstalled")
    /\ UNCHANGED <<mcpUp, verdict, bot, titleOk, surface, snapshot, mem, route, history, resets, last, cur, reqs>>

(* /undo rewinds the Transcript only; the prefix is the session's, not the transcript's. *)
UserUndoes ==
    /\ Can("Undo") /\ history
    /\ Fire("Undo")
    /\ UNCHANGED <<mcpUp, verdict, bot, titleOk, surface, snapshot, pending, mem, skills, route, history, resets, last, cur, reqs>>

(* /model: documented reset; the snapshot's identity lines follow the new route. *)
UserSwitchesModel ==
    /\ Can("ModelSwitch") /\ route = "primary"
    /\ route' = "switched" /\ resets' = resets + 1 /\ Fire("ModelSwitch")
    /\ snapshot' = IF snapshot.ok THEN [snapshot EXCEPT !.route = "switched"] ELSE snapshot
    /\ UNCHANGED <<mcpUp, verdict, bot, titleOk, surface, pending, mem, skills, history, last, cur, reqs>>

(* Failover: documented reset; the retry goes to the fallback. *)
ProviderFailsOver ==
    /\ Can("Failover") /\ route = "primary" /\ snapshot.ok
    /\ route' = "fallback" /\ resets' = resets + 1 /\ Fire("Failover")
    /\ snapshot' = [snapshot EXCEPT !.route = "fallback"]
    /\ Send(resets + 1, [snapshot EXCEPT !.route = "fallback"], surface)
    /\ UNCHANGED <<mcpUp, verdict, bot, titleOk, surface, pending, mem, skills, history>>

(* Restart and resume: both values are read back from the session row byte for byte. *)
ProcessRestarts ==
    /\ Can("Restart") /\ history /\ route # "fallback"
    /\ mcpUp' \in BOOLEAN /\ Fire("Restart")
    /\ UNCHANGED <<verdict, bot, titleOk, surface, snapshot, pending, mem, skills, route, history, resets, last, cur, reqs>>

(* Compression: both values are rebuilt from current state; late tools join the surface. *)
ContextCompressed ==
    /\ Can("Compress") /\ history
    /\ resets' = resets + 1 /\ Fire("Compress")
    /\ snapshot' = Build(route) /\ surface' = PinSurface /\ pending' = {}
    /\ UNCHANGED <<mcpUp, verdict, bot, titleOk, mem, skills, route, history, last, cur, reqs>>

(* /reload mcp: documented reset; the surface is re-pinned. *)
UserReloadsMcp ==
    /\ Can("ReloadMcp") /\ history
    /\ resets' = resets + 1 /\ surface' = PinSurface /\ Fire("ReloadMcp")
    /\ pending' = pending \ {"tools"}
    /\ UNCHANGED <<mcpUp, verdict, bot, titleOk, snapshot, mem, skills, route, history, last, cur, reqs>>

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
    /\ surface \in Seq(ToolNames) /\ snapshot \in PromptVals /\ pending \subseteq Notes
    /\ mem \in 0..1 /\ skills \in 0..1 /\ route \in Routes /\ history \in BOOLEAN /\ resets \in Nat
    /\ last \in ReqVals /\ cur \in ReqVals /\ reqs \in 0..MaxRequests
    /\ fired \in [AllEvents -> 0..2]

(* Same rule as CachePrefixOld!PrefixStable. *)
PrefixStable ==
    (last.ok /\ cur.ok /\ last.resets = cur.resets) =>
        (last.sys = cur.sys /\ last.tools = cur.tools)

(* Same rule as CachePrefixOld!LateToolReachable; new: tool_call dispatches any available tool
   the surface does not list. *)
Available == (IF verdict THEN {"t"} ELSE {}) \cup (IF mcpUp THEN {"m"} ELSE {})
               \cup (IF Authorized THEN {"msg"} ELSE {})
ViaBridge(x) == "s" \in Range(surface)
LateToolReachable == history => \A x \in Available : x \in Range(surface) \/ ViaBridge(x)
=============================================================================

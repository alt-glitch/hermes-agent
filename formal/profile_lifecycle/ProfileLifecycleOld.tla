---------------------------- MODULE ProfileLifecycleOld ----------------------------
(***************************************************************************)
(* One named profile home, profiles/p, as the ORIGINAL code manages it     *)
(* (baseline 770108ef16).                                                  *)
(*                                                                         *)
(* A writer holds the home's PATH, resolved while the profile was live.    *)
(* Delete tombstones the name (profiles/.deleted/p), removes the tree, and *)
(* records the delete as finished. Create clears the tombstone, then       *)
(* publishes a staged tree with one rename. The only guards against a      *)
(* stale writer are path checks:                                           *)
(*  - the os.mkdir audit hook (hermes_constants._refuse_retired_profile_   *)
(*    home) refuses to create a MISSING home whose tombstone exists;       *)
(*  - mkdir_under_hermes_home(home/sub) refuses when the home is missing   *)
(*    or tombstoned (assert_named_profile_home_live).                      *)
(* Neither knows WHICH life of the name the writer was bound to.           *)
(***************************************************************************)
EXTENDS Naturals

CONSTANT MaxGen            \* how many times the name may be created

VARIABLES
    home,      \* "absent" | "present": does profiles/p exist on disk
    files,     \* generations whose data sits inside profiles/p
    tomb,      \* "none" | "incomplete" | "deleted": profiles/.deleted/p
    gen,       \* current life of the name; 0 = never created
    erased,    \* history: a delete removed the tree and no create has published since
    cpc,       \* create_profile: "idle" | "cleared" (tombstone cleared, staging not yet published)
    dpc,       \* delete_profile: "idle" | "tombed" | "removed"
    wgen       \* the writer's bound life (0 = not bound yet)

vars == <<home, files, tomb, gen, erased, cpc, dpc, wgen>>

Live == gen > 0 /\ ~erased /\ dpc = "idle" /\ tomb = "none" /\ home = "present"

TypeOK ==
    /\ home \in {"absent", "present"}
    /\ files \subseteq 1..MaxGen
    /\ tomb \in {"none", "incomplete", "deleted"}
    /\ gen \in 0..MaxGen
    /\ erased \in BOOLEAN
    /\ cpc \in {"idle", "cleared"}
    /\ dpc \in {"idle", "tombed", "removed"}
    /\ wgen \in 0..MaxGen

Init ==
    /\ home = "absent" /\ files = {} /\ tomb = "none" /\ gen = 0 /\ erased = FALSE
    /\ cpc = "idle" /\ dpc = "idle" /\ wgen = 0

(* hermes_cli/profiles.py:create_profile, up to clear_named_profile_deleted (1397).
   An empty shell under a finished-delete tombstone is rmtree'd first (1375-1381);
   an unfinished delete's leftover or an existing home refuses the create. *)
CreateClearsTombstone ==
    /\ cpc = "idle" /\ dpc = "idle" /\ gen < MaxGen
    /\ \/ home = "absent"
       \/ home = "present" /\ tomb = "deleted" /\ ~Live
    /\ home' = "absent" /\ files' = {}
    /\ tomb' = "none"
    /\ cpc' = "cleared"
    /\ UNCHANGED <<gen, erased, dpc, wgen>>

(* hermes_cli/profiles_initialization.py:publish_staging: staging.rename(profile_dir).
   POSIX rename replaces an EMPTY destination dir; a non-empty one makes the create
   lose with "already exists" (its cleared tombstone stays cleared). *)
CreatePublishes ==
    /\ cpc = "cleared"
    /\ IF home = "absent" \/ files = {}
       THEN /\ home' = "present" /\ files' = {gen + 1} /\ gen' = gen + 1
            /\ erased' = FALSE
       ELSE UNCHANGED <<home, files, gen, erased>>
    /\ cpc' = "idle"
    /\ UNCHANGED <<tomb, dpc, wgen>>

(* Any long-lived process (Desktop serve, a turn, a cron run) resolves the home path
   while the profile is live and keeps it: get_profile_dir / get_hermes_home. *)
WriterBindsHome ==
    /\ wgen = 0 /\ Live
    /\ wgen' = gen
    /\ UNCHANGED <<home, files, tomb, gen, erased, cpc, dpc>>

(* hermes_cli/profiles.py:delete_profile 1734: mark_named_profile_deleted(incomplete=True). *)
DeleteTombstones ==
    /\ dpc = "idle" /\ cpc = "idle" /\ Live
    /\ tomb' = "incomplete" /\ dpc' = "tombed"
    /\ UNCHANGED <<home, files, gen, erased, cpc, wgen>>

(* delete_profile 1786: _rmtree_with_retry(profile_dir). *)
DeleteRemovesTree ==
    /\ dpc = "tombed"
    /\ home' = "absent" /\ files' = {} /\ erased' = TRUE /\ dpc' = "removed"
    /\ UNCHANGED <<tomb, gen, cpc, wgen>>

(* hermes_cli/profiles_remove.py:record_delete_finished: rewrite an EXISTING record only. *)
DeleteRecordsFinished ==
    /\ dpc = "removed"
    /\ tomb' = IF tomb = "none" THEN "none" ELSE "deleted"
    /\ dpc' = "idle"
    /\ UNCHANGED <<home, files, gen, erased, cpc, wgen>>

(* A raw writer: Path(get_hermes_home() / "logs" / "curator").mkdir(parents=True, exist_ok=True)
   (agent/curator.py:_reports_root 476-480; same shape in tui_gateway/server.py:_pet_gen_root
   and tui_gateway/prompt_attachments.py 324-325), then a file. With the home present the subdir
   is made and the file lands. With the home missing, pathlib falls back to os.mkdir(home), and
   the audit hook (hermes_constants.py:534) refuses only when a tombstone exists. *)
RawWriterMkdirs ==
    /\ wgen > 0
    /\ home = "present" \/ tomb = "none"
    /\ home' = "present"
    /\ files' = files \cup {wgen}
    /\ UNCHANGED <<tomb, gen, erased, cpc, dpc, wgen>>

(* A guarded writer: mkdir_under_hermes_home(home / "memories") (hermes_constants.py:602, which
   checks assert_named_profile_home_live and never makes the home itself), then a file, as
   tools/memory_tool_store.py:MemoryStore.load_from_disk / _mutate do. *)
GuardedWriterWrites ==
    /\ wgen > 0
    /\ home = "present" /\ tomb = "none"
    /\ files' = files \cup {wgen}
    /\ UNCHANGED <<home, tomb, gen, erased, cpc, dpc, wgen>>

Next ==
    \/ CreateClearsTombstone \/ CreatePublishes
    \/ WriterBindsHome
    \/ DeleteTombstones \/ DeleteRemovesTree \/ DeleteRecordsFinished
    \/ RawWriterMkdirs \/ GuardedWriterWrites

Spec == Init /\ [][Next]_vars

(* PP-03: after delete(p), nothing but a create brings profiles/p back. *)
NoResurrection == erased => home = "absent"

(* PP-03 (generation form): the home holds only data of the name's current life. *)
NoStaleWrite == files \subseteq {gen}
=============================================================================

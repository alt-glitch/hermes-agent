# Brief: mine one slice of the fix history into bug classes

Read `/home/dev/workspaces/_refs/notes/briefs/COMMON.md` first.

You own one slice of the fix history (named in your kickoff). The history has ~39,900
`fix` commits. Work in `/home/dev/workspaces/_refs/hermes-baseline` (read-only).

## Method

1. List your slice: `git log --format='%h %ad %s' --date=short -i -E --grep='<pattern>'`
   and by scope (`^fix\(<scope>\)`), plus pickaxe (`-S`, `-G`) for the symbols that matter.
   Count it. Sample widely across the whole date range, not only recent commits.
2. Read commit messages in bulk (`git log --format='%h %s%n%b' ...`). They are unusually
   descriptive here: the subject often states the invariant. Read diffs
   (`git show --stat`, `git show <sha> -- <file>`) for the classes you keep.
3. Cluster into RECURRING classes: the same kind of mistake fixed three or more times.
   One-off bugs are not classes. Aim for 8 to 20 classes for your slice. Prefer classes
   whose invariant can be stated as a property over generated inputs or over generated
   interleavings of operations.
4. For each class, find where the invariant lives in the current code
   (`path:function`), and try to break the CURRENT baseline code: a concrete input or
   operation sequence that still violates the invariant today. Run it if you can
   (python at `/home/dev/workspaces/_refs/baseline-home` may not be provisioned; plain
   `python3` with stdlib-only modules often works; otherwise reason from the code and
   label it `suspected`). A confirmed counterexample is the most valuable thing you can
   return.

## Report

Write `/home/dev/workspaces/_refs/notes/bugclasses/<slice>.md`, at most 450 lines:

```
## <class id>: <short name>
- Invariant: one falsifiable sentence, in user-visible terms.
- Recurrence: N fixes, date range. SHAs: 5 to 10 representative ones with subjects.
- Root cause pattern: why this kept breaking (the structural reason, one or two lines).
- Lives in: path:function (baseline tree).
- Property test: generator (what is generated), action/model (what is run), assertion.
  Name the tool: Hypothesis (stateful RuleBasedStateMachine where interleavings matter)
  or fast-check for TS.
- Formal model candidate: yes/no, and the state variables if yes.
- Counterexample in baseline: confirmed (repro steps + output) | suspected (why) | none found.
- Design that removes it by construction: one or two lines.
```

End the file with a table: class id, recurrence count, test tool, counterexample status.

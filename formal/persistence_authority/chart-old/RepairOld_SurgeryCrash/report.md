# RepairOld

TLC reached 30 states and 33 steps. The chart draws 30 states and 31 arrows.
The view hides 2 steps, so the chart does not draw them.

## RepairAttemptsBounded breaks
The shortest path has 13 steps:
0. No process, ledger empty, 0 surgeries run
1. a process starts and finds state.db damaged: Process found the store damaged, ledger empty, 0 surgeries run
2. backup, scratch copy, strategies start: Repair surgery running, ledger empty, 1 surgeries run
3. the process dies mid-surgery: No process, ledger empty, 1 surgeries run
4. a process starts and finds state.db damaged: Process found the store damaged, ledger empty, 1 surgeries run
5. backup, scratch copy, strategies start: Repair surgery running, ledger empty, 2 surgeries run
6. every strategy fails: Recording the failure, ledger empty, 2 surgeries run
7. write_text records the failure: No process, ledger 1 failure, 2 surgeries run
8. a process starts and finds state.db damaged: Process found the store damaged, ledger 1 failure, 2 surgeries run
9. backup, scratch copy, strategies start: Repair surgery running, ledger 1 failure, 3 surgeries run
10. every strategy fails: Recording the failure, ledger 1 failure, 3 surgeries run
11. write_text records the failure: No process, ledger 2 failures, 3 surgeries run
12. a process starts and finds state.db damaged: Process found the store damaged, ledger 2 failures, 3 surgeries run
13. backup, scratch copy, strategies start: Repair surgery running, ledger 2 failures, 4 surgeries run

## Rules that hold
TypeOK, NoDeadlock

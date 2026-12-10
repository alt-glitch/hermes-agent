# RepairOld

TLC reached 46 states and 47 steps. The chart draws 46 states and 45 arrows.
The view hides 2 steps, so the chart does not draw them.

## RepairAttemptsBounded breaks
The shortest path has 14 steps:
0. No process, ledger empty, 0 surgeries run
1. a process starts and finds state.db damaged: Process found the store damaged, ledger empty, 0 surgeries run
2. backup, scratch copy, strategies start: Repair surgery running, ledger empty, 1 surgeries run
3. every strategy fails: Recording the failure, ledger empty, 1 surgeries run
4. write_text records the failure: No process, ledger 1 failure, 1 surgeries run
5. a process starts and finds state.db damaged: Process found the store damaged, ledger 1 failure, 1 surgeries run
6. backup, scratch copy, strategies start: Repair surgery running, ledger 1 failure, 2 surgeries run
7. every strategy fails: Recording the failure, ledger 1 failure, 2 surgeries run
8. write_text records the failure: No process, ledger 2 failures, 2 surgeries run
9. a process starts and finds state.db damaged: Process found the store damaged, ledger 2 failures, 2 surgeries run
10. backup, scratch copy, strategies start: Repair surgery running, ledger 2 failures, 3 surgeries run
11. every strategy fails: Recording the failure, ledger 2 failures, 3 surgeries run
12. the process dies mid write_text, ledger torn: No process, ledger torn, 3 surgeries run
13. a process starts and finds state.db damaged: Process found the store damaged, ledger torn, 3 surgeries run
14. backup, scratch copy, strategies start: Repair surgery running, ledger torn, 4 surgeries run

## Rules that hold
TypeOK, NoDeadlock

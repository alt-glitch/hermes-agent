# TokenLockOld

TLC reached 98 states and 192 steps. The chart draws 67 states and 138 arrows.
The view hides 34 steps, so the chart does not draw them.

## OneHolderPerToken breaks
The shortest path has 7 steps:
0. P1 starting, P2 starting, lock file: none
1. P1 finds no lock file: P1 about to create the lock file, P2 starting, lock file: none
2. P1 creates the lock file (O_EXCL): P1 created the lock file, record not written, P2 starting, lock file: empty
3. P2 reads an empty lock file: P1 created the lock file, record not written, P2 read an empty lock file, lock file: empty
4. P2 unlinks the lock file: P1 created the lock file, record not written, P2 about to create the lock file, lock file: none
5. P2 creates the lock file (O_EXCL): P1 created the lock file, record not written, P2 created the lock file, record not written, lock file: empty
6. P1 writes its record: P1 serving the token, P2 created the lock file, record not written, lock file: empty
7. P2 writes its record: P1 serving the token, P2 serving the token, lock file: P2's record

## Rules that hold
TypeOK

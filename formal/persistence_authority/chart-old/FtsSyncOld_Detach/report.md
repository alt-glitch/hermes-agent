# FtsSyncOld

TLC reached 68 states and 140 steps. The chart draws 9 states and 20 arrows.
The chart does not draw 56 steps that stay in one chart state.

## WritesKeepIndexAttached breaks
The shortest path has 3 steps:
0. Session out of search scope, no messages
1. a message is appended: Session out of search scope, index in step
2. the session's source or delegate marker changes: Session in search scope, index misses its rows
3. a delete trips index corruption, FTS detached: FTS detached, search scans canonical rows

## Rules that hold
TypeOK, NoDeadlock

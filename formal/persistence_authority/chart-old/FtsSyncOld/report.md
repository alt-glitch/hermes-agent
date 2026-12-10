# FtsSyncOld

TLC reached 68 states and 140 steps. The chart draws 9 states and 20 arrows.
The chart does not draw 56 steps that stay in one chart state.

## SearchMatchesProjection breaks
The shortest path has 2 steps:
0. Session out of search scope, no messages
1. a message is appended: Session out of search scope, index in step
2. the session's source or delegate marker changes: Session in search scope, index misses its rows

## Rules that hold
TypeOK, NoDeadlock

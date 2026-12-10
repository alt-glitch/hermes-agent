# WriterOld

TLC reached 108 states and 288 steps. The chart draws 13 states and 15 arrows.

## AckedWriteNeverLost breaks
The shortest path has 4 steps:
0. Other process idle, Usage delta not sent, Search not asked
1. an API call's usage is queued: Other process idle, Usage delta queued (accepted), Search not asked
2. it takes the write lock: Other process holding the write lock, Usage delta queued (accepted), Search not asked
3. BEGIN IMMEDIATE is busy, retry: Other process holding the write lock, Usage delta queued, writer retrying, Search not asked
4. patience spent, delta dropped: Other process holding the write lock, Usage delta dropped, Search not asked

## Rules that hold
TypeOK, NoDeadlock

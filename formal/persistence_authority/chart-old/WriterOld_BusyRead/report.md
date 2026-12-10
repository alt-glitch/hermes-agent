# WriterOld

TLC reached 108 states and 288 steps. The chart draws 13 states and 15 arrows.

## BusyNeverReadsAsEmpty breaks
The shortest path has 4 steps:
0. Other process idle, Usage delta not sent, Search not asked
1. the user searches: Other process idle, Usage delta not sent, Search asked
2. it takes an exclusive lock: Other process holding an exclusive lock, Usage delta not sent, Search asked
3. the read waits on the lock: Other process holding an exclusive lock, Usage delta not sent, Search waiting on the lock
4. lock timeout read as no matches: Other process holding an exclusive lock, Usage delta not sent, Search returned nothing

## Rules that hold
TypeOK, NoDeadlock

# OAuthRefreshOld

TLC reached 153 states and 204 steps. The chart draws 14 states and 29 arrows.
The view hides 52 steps, so the chart does not draw them.

## CommittedRotationKept breaks
The shortest path has 4 steps:
0. store holds the live pair
1. A's pool takes the flock and re-reads the row: A: re-read under the flock
2. A POSTs the live token; the server rotates: A: POST answered, nothing committed
3. A saves the pool row: A: row saved, singleton not yet
4. A dies holding the lock: pool row live, singleton spent

## Rules that hold
TypeOK, NoDeadlock

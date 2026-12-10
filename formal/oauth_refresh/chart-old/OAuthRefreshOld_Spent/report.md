# OAuthRefreshOld

TLC reached 153 states and 204 steps. The chart draws 14 states and 29 arrows.
The view hides 52 steps, so the chart does not draw them.

## NoSpentPairServed breaks
The shortest path has 3 steps:
0. store holds the live pair
1. A's chat path takes the flock and re-reads the singleton: A: re-read under the flock
2. A POSTs the live token; the server rotates: A: POST answered, nothing committed
3. A dies holding the lock: store holds a spent pair

## Rules that hold
TypeOK, NoDeadlock

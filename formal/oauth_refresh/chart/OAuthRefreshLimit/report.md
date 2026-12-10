# OAuthRefreshNew

TLC reached 29 states and 38 steps. The chart draws 6 states and 7 arrows.
The view hides 10 steps, so the chart does not draw them.

## NoLoginLostToRefresh breaks
The shortest path has 3 steps:
0. store holds the live pair
1. a process takes the lock and writes the intent: lock held, intent on file, POST next
2. a process POSTs the live token; the server rotates: lock held, POST answered, commit next
3. a process dies holding the lock: holder died: intent left on file

## Rules that hold
TypeOK, NoDeadlock

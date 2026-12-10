# TuiClaimOld

TLC reached 23 states and 33 steps. The chart draws 9 states and 17 arrows.
The view hides 5 steps, so the chart does not draw them.

## OneBusyOwner breaks
The shortest path has 4 steps:
0. No turn
1. you submit a prompt; the session reads idle: prompt.submit saw the session idle
2. auto-continue claims the session: Auto-continue holds the claim, waiting for its slot
3. auto-continue gets its slot and starts the turn: Auto-continue turn running
4. prompt.submit claims and starts the turn: Two turns on one agent

## Rules that hold
TypeOK, NoDeadlock

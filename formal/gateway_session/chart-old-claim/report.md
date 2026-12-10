# TuiClaimOld

TLC reached 39 states and 62 steps. The chart draws 8 states and 15 arrows.
The chart does not draw 9 steps that stay in one chart state.
The view hides 13 steps, so the chart does not draw them.

## OneBusyOwner breaks
The shortest path has 3 steps:
0. No turn
1. auto-continue claims the session: Auto-continue holds the claim, waiting for its slot
2. you press Stop: Auto-continue waiting for its slot, claim cleared
3. auto-continue gets its slot and starts the turn: Auto-continue turn running, session marked idle

## Rules that hold
TypeOK, NoDeadlock

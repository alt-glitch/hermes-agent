# PoolStatusOld

TLC reached 130 states and 529 steps. The chart draws 4 states and 8 arrows.
The chart does not draw 274 steps that stay in one chart state.
The view hides 77 steps, so the chart does not draw them.

## LastActionWins breaks
The shortest path has 2 steps:
0. auth.json: e1 ok
1. A marks e1 exhausted (402): auth.json: e1 exhausted
2. B resets e1: auth.json: e1 exhausted, though the last action was a reset

## Rules that hold
TypeOK, NoDeadlock

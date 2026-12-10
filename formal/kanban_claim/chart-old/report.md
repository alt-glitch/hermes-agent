# KanbanOld

TLC reached 34 states and 124 steps. The chart draws 11 states and 21 arrows.
The chart does not draw 75 steps that stay in one chart state.

## BreakerHoldsUntilOperator breaks
The shortest path has 3 steps:
0. Ready
1. the dispatcher claims it: Running
2. the run crashes or times out: Blocked by the breaker
3. another card completes (recompute, default limit): Ready though the breaker tripped

## Rules that hold
TypeOK

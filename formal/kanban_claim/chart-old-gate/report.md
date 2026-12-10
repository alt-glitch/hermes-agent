# KanbanOld

TLC reached 34 states and 124 steps. The chart draws 11 states and 21 arrows.
The chart does not draw 75 steps that stay in one chart state.

## ReadyOnlyWhenParentsDone breaks
The shortest path has 3 steps:
0. Ready
1. the dispatcher claims it: Running
2. the worker links an open parent: Running, waiting on a parent it linked
3. a reclaim ends the run: Ready while its parent is open

## Rules that hold
TypeOK

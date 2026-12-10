# UpdateLockOld

TLC reached 44 states and 79 steps. The chart draws 9 states and 17 arrows.
The chart does not draw 32 steps that stay in one chart state.
The view hides 12 steps, so the chart does not draw them.

## NoWedge breaks
The shortest path has 5 steps:
0. No update yet
1. an older update writes its breadcrumb: Update running
2. 20 minutes pass: Update running
3. the updater is killed: Updater killed, its marker left
4. its pid number goes to another process: Updater killed, its marker left
5. a second `hermes update` is refused: Updater dead over 20 min, a second update still refused

## Rules that hold
TypeOK, NoDeadlock

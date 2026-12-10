# TreeSwitchOld

TLC reached 100 states and 236 steps. The chart draws 10 states and 18 arrows.
The chart does not draw 140 steps that stay in one chart state.

## NeverMixed breaks
The shortest path has 3 steps:
0. Checkout at the old version
1. `hermes update` arms the move: Update armed, nothing moved yet
2. git writes a file in place: git moving files in place: tree half old, half new
3. Hermes is launched: A launch imported a half-moved tree

## Rules that hold
TypeOK, NoDeadlock

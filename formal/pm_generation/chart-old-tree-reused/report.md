# TreeSwitchOld

TLC reached 78 states and 160 steps. The chart draws 10 states and 14 arrows.
The chart does not draw 89 steps that stay in one chart state.

## NeverMixed breaks
The shortest path has 5 steps:
0. Checkout at the old version
1. `hermes update` arms the move: Update armed, nothing moved yet
2. git writes a file in place: git moving files in place: tree half old, half new
3. the updater is killed: Updater killed, tree half moved
4. its pid number goes to another process: Updater killed, tree half moved
5. Hermes is launched: A launch imported a half-moved tree

## Rules that hold
TypeOK, NoDeadlock

# GenerationGcOld

TLC reached 66 states and 197 steps. The chart draws 6 states and 9 arrows.
The chart does not draw 146 steps that stay in one chart state.

## GcReclaimsUnused breaks
The shortest path has 4 steps:
0. Old generation selected
1. a day passes: Old generation selected
2. an install starts a new generation: Building a new generation
3. the install selects it: New generation selected, old one kept
4. `hermes pm gc` runs: gc ran and kept an unused old generation

## Rules that hold
TypeOK, NoDeadlock

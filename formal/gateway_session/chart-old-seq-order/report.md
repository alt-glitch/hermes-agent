# EventSeqOld

TLC reached 15 states and 20 steps. The chart draws 4 states and 5 arrows.
The chart does not draw 4 steps that stay in one chart state.
The view hides 4 steps, so the chart does not draw them.

## WireInSeqOrder breaks
The shortest path has 4 steps:
0. Connected, nothing sent yet
1. the turn's message.complete gets its seq: Connected, a numbered frame not yet written
2. a tool's progress frame gets its seq: Connected, a numbered frame not yet written
3. a tool's progress frame is written: Connected, a numbered frame not yet written
4. the turn's message.complete is written: Connected, frames arrived out of order

## Rules that hold
TypeOK, NoDeadlock

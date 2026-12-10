# EventSeqOld

TLC reached 83 states and 136 steps. The chart draws 11 states and 20 arrows.
The chart does not draw 26 steps that stay in one chart state.
The view hides 16 steps, so the chart does not draw them.

## ReplayCoversEverySeq breaks
The shortest path has 6 steps:
0. Connected, nothing sent yet
1. the turn's message.complete gets its seq: Connected, a numbered frame not yet written
2. a tool's progress frame gets its seq: Connected, a numbered frame not yet written
3. a tool's progress frame is written: Connected, a numbered frame not yet written
4. the socket drops: Socket dropped, a numbered frame not yet written
5. the turn's message.complete is written to the dead socket: Socket dropped
6. the client reconnects and replays from its last seq: Reconnected, the client is missing a frame

## Rules that hold
TypeOK, NoDeadlock

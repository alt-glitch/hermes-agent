# OutboundWriteOld

TLC reached 11 states and 15 steps. The chart draws 9 states and 9 arrows.
The view hides 4 steps, so the chart does not draw them.

## FinalShownExactlyOnce breaks
The shortest path has 4 steps:
0. Streaming: preview shows nothing
1. the preview send is acked: Preview sent: preview shows part 1
2. the final edit times out but landed: Final edit failed: preview shows the whole answer, believed part 1
3. the cursor-strip edit fails: Edits over, tail pending: preview shows the whole answer, believed part 1
4. the tail is sent as a new message: Answer delivered: preview shows the whole answer, a second message shows part 2 again

## Rules that hold
TypeOK, NoDeadlock

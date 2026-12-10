# GatewaySessionOld

TLC reached 52 states and 77 steps. The chart draws 10 states and 20 arrows.
The chart does not draw 12 steps that stay in one chart state.
The view hides 9 steps, so the chart does not draw them.

## NoStaleOutput breaks
The shortest path has 7 steps:
0. Idle
1. a message arrives and joins the FIFO: Idle, a message is queued
2. the next queued message starts a turn: Turn running
3. a steer arrives, the agent buffers it: Turn running
4. the model gives its last reply: Last model reply given, turn not yet released
5. the runner sends the reply first, keeping the leftover steer: Sending the reply, then a follow-up turn
6. you send Stop: Sending the reply, then a follow-up turn
7. the reply is sent: The chat shows a reply from before Stop

## Rules that hold
TypeOK, NoDeadlock

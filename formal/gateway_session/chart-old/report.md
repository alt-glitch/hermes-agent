# GatewaySessionOld

TLC reached 28 states and 36 steps. The chart draws 7 states and 11 arrows.
The chart does not draw 7 steps that stay in one chart state.
The view hides 3 steps, so the chart does not draw them.

## FollowUpsDeliveredOnceInOrder breaks
The shortest path has 6 steps:
0. Idle
1. a message arrives and joins the FIFO: Idle, a message is queued
2. the next queued message starts a turn: Turn running
3. the model gives its last reply: Last model reply given, turn not yet released
4. a steer arrives, the agent buffers it: Last model reply given, turn not yet released
5. the runner releases the session: Turn over, its reply waits to be sent
6. the reply is sent: Idle, a message never reached the model

## Rules that hold
TypeOK, NoDeadlock

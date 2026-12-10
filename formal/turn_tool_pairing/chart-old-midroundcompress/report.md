# TurnPairingOld

TLC reached 1,409 states, more than the chart budget of 500, so the chart draws only the bug paths: 4 states and 5 arrows.

## EveryCallAnsweredOnce breaks
The shortest path has 9 steps:
0. Waiting for your message
1. you send a message: Asking the model
2. the model asks for two tools, one unknown (answered with an error row): Sequential tool round
3. a tool starts: Sequential tool round
4. a tool returns: Sequential tool round
5. every call answered, next request: Asking the model
6. the model asks for two tools: Sequential tool round
7. a tool starts: Sequential tool round
8. the compressor runs mid-round and appends the task replay after the open call: Sequential tool round
9. a tool returns: A result sits after the task replay (the sender drops it, stubs its call)

## Rules that hold
TypeOK, NoDeadlock

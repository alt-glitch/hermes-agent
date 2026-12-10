# TurnPairingOld

TLC reached 5,031 states, more than the chart budget of 500, so the chart draws only the bug paths: 5 states and 5 arrows.

## EveryCallAnsweredOnce breaks
The shortest path has 5 steps:
0. Waiting for your message
1. you send a message: Asking the model
2. the model asks for two tools: Concurrent tool round
3. a tool starts: Concurrent tool round
4. you press stop: Stop pressed, concurrent tools running
5. after a short wait the batch writes 'skipped' for every slot without a result: A 'skipped' row stands for a tool that ran

## Rules that hold
TypeOK, NoDeadlock

# TurnPairingOld

TLC reached 5,031 states, more than the chart budget of 500, so the chart draws only the bug paths: 4 states and 3 arrows.

## ValidPrefixAtExit breaks
The shortest path has 3 steps:
0. Waiting for your message
1. you send a message: Asking the model
2. the model asks for two tools: Sequential tool round
3. saving the tool-call row fails: Turn over, a call left unanswered

## Rules that hold
TypeOK, NoDeadlock

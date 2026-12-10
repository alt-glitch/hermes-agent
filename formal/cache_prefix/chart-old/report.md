# CachePrefixOld

TLC reached 61,922 states, more than the chart budget of 500, so the chart draws only the bug paths: 5 states and 3 arrows.

## PrefixStable breaks
The shortest path has 3 steps:
0. Prefix no message sent yet, MCP server not connected
1. you send the first message [pins tools[] and the prompt]: Prefix pinned by the first message, MCP server not connected
2. a slow MCP server connects: Prefix pinned by the first message, MCP server its tool is registered
3. you send a message [tools[] or the prompt changed]: Prefix last two requests differ: cache broken, MCP server its tool is registered

## Rules that hold
TypeOK, NoDeadlock

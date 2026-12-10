# InboundDedupeOld

TLC reached 33 states and 55 steps. The chart draws 16 states and 21 arrows.
The chart does not draw 6 steps that stay in one chart state.
The view hides 8 steps, so the chart does not draw them.
The model goes from Message X queued, Receiving adapter replacement adapter, X not in its cache to Message X queued, Receiving adapter replacement adapter by the redelivery joins the running row as a second waiter, which the regions chart cannot show. So the chart draws parent states in place of regions.

## MessageIdActsOnce breaks
The shortest path has 5 steps:
0. Message X not received, Receiving adapter first adapter
1. X arrives and is admitted: Message X queued, Receiving adapter first adapter
2. the turn starts: Message X turn running, Receiving adapter first adapter
3. the reconnect watcher installs a new adapter: Message X turn running, Receiving adapter replacement adapter, X not in its cache
4. the redelivery joins the running row as a second waiter: Message X turn running, two callers waiting on it, Receiving adapter replacement adapter
5. the turn ends and its reply is sent: Message X answered twice, Receiving adapter replacement adapter

## Rules that hold
TypeOK, NoDeadlock

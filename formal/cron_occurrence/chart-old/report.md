# CronOccurrenceOld

TLC reached 332 states and 761 steps. The chart draws 5 states and 7 arrows.
The chart does not draw 338 steps that stay in one chart state.
The view hides 220 steps, so the chart does not draw them.

## OneRunPerOccurrence breaks
The shortest path has 7 steps:
0. 12:00 due, not dispatched
1. five minutes pass: 12:00 due, not dispatched
2. five minutes pass: 12:00 due, not dispatched
3. the external provider fires: 12:00 dispatched, not started
4. run_job starts: 12:00 running (the twin record still says 12:00)
5. the run finishes (mark_job_run): 12:00 ran once (the twin record still says 12:00)
6. the misfire sweep fires an overdue record: 12:00 ran once (the twin record still says 12:00)
7. run_job starts: 12:00 has started twice

## Rules that hold
TypeOK, NoDeadlock

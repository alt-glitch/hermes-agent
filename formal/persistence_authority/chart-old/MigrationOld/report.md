# MigrationOld

TLC reached 57 states and 81 steps. The chart draws 13 states and 22 arrows.
The view hides 16 steps, so the chart does not draw them.

## StampImpliesBackfilled breaks
The shortest path has 4 steps:
0. Not stamped, 0 of 2 backfills done
1. a process opens the store: Open running backfill 1, 0 of 2 done
2. disk full: logged at DEBUG, chain goes on: Open running backfill 2, 0 of 2 done
3. the backfill commits: Open about to stamp, 1 of 2 done
4. schema_version is stamped: Stamped current, a backfill never ran

## Rules that hold
TypeOK, NoDeadlock

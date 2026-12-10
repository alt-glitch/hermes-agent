# ProfileLifecycleOld

TLC reached 28 states and 43 steps. The chart draws 10 states and 10 arrows.
The chart does not draw 21 steps that stay in one chart state.
The step delete writes the tombstone changes Profile and Writer at the same time.

## NoStaleWrite breaks
The shortest path has 9 steps:
0. Profile never created, Writer no home bound
1. create clears the tombstone: Profile being created, Writer no home bound
2. create publishes the staged home: Profile live, Writer no home bound
3. a process binds the live home: Profile live, Writer bound to the current life
4. delete writes the tombstone: Profile being deleted, Writer bound to an ended life
5. delete removes the tree: Profile being deleted, Writer bound to an ended life
6. delete records it finished: Profile deleted, Writer bound to an ended life
7. create clears the tombstone: Profile being created, Writer bound to an ended life
8. create publishes the staged home: Profile live, Writer bound to an ended life
9. a guarded writer writes: Profile live, holding a dead life's data, Writer bound to an ended life

## Rules that hold
TypeOK

# RestartObligationOld

TLC reached 40 states and 73 steps. The chart draws 25 states and 33 arrows.
The view hides 26 steps, so the chart does not draw them.
The step the updater is killed changes Update and Who owes G at the same time.
The step the update asks G to drain; G accepts changes Update, Gateway and Who owes G at the same time.
The step the drain wait runs out with G busy; the record is retired changes Update and Who owes G at the same time.
The step the update arms the host restart obligation changes Update and Who owes G at the same time.
The step G is relaunched (completion, watcher or next launch) changes Gateway and Who owes G at the same time.
The step the fleet restart arms a relaunch watcher changes Update and Who owes G at the same time.
The step the update finishes changes Update and Who owes G at the same time.

## ObligationKept breaks
The shortest path has 4 steps:
0. Update Before the drain request, Gateway G serving, Who owes G Nothing asked yet
1. the update writes the pause record naming G: Update Before the drain request, Gateway G serving, Who owes G Nothing asked yet (the pause record + the updater's memory ready)
2. the update asks G to drain; G accepts: Update Waiting for G to drain, Gateway G draining (exits once idle), Who owes G Owed by the pause record + the updater's memory
3. the drain wait runs out with G busy; the record is retired: Update Drain over, update goes on, Gateway G draining (exits once idle), Who owes G Owed by the updater's memory
4. the updater is killed: Update Updater killed, Gateway G draining (exits once idle), Who owes G Owed by nothing

## Rules that hold
TypeOK, NoDeadlock

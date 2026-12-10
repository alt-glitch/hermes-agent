# AppQuitOld

TLC reached 88 states and 232 steps. The chart draws 15 states and 21 arrows.
The view hides 12 steps, so the chart does not draw them.
The step SSH teardown ends, quit re-enters: the app exits changes App and SSH at the same time.
The step SSH teardown ends, quit re-enters and asks changes App and SSH at the same time.

## QuitIsOneWay breaks
The shortest path has 4 steps:
0. App Running, Ensure client No ensure client, SSH No SSH backend, Renderer No turn reported
1. an SSH backend connects: App Running, Ensure client No ensure client, SSH SSH backend up, Renderer No turn reported
2. you quit: teardown starts: App Quitting: teardown runs, quit held, Ensure client No ensure client, SSH SSH backend up, Renderer No turn reported
3. a renderer reports a live turn: App Quitting: teardown runs, quit held, Ensure client No ensure client, SSH SSH backend up, Renderer A turn is reported
4. SSH teardown ends, quit re-enters and asks: App Asking again, the teardown already ran, Ensure client No ensure client, SSH SSH backend closed, Renderer A turn is reported

## Rules that hold
TypeOK, NoDeadlock

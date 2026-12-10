# AppQuitOld

TLC reached 88 states and 232 steps. The chart draws 15 states and 21 arrows.
The view hides 12 steps, so the chart does not draw them.
The step SSH teardown ends, quit re-enters: the app exits changes App and SSH at the same time.
The step SSH teardown ends, quit re-enters and asks changes App and SSH at the same time.

## QuitStopsEveryChild breaks
The shortest path has 2 steps:
0. App Running, Ensure client No ensure client, SSH No SSH backend, Renderer No turn reported
1. a dial spawns `hermes gateway ensure`: App Running, Ensure client untracked ensure client starting the gateway, SSH No SSH backend, Renderer No turn reported
2. you quit, nothing to wait for: the app exits: App Quit: the app process is gone, Ensure client untracked ensure client starting the gateway, SSH No SSH backend, Renderer No turn reported

## Rules that hold
TypeOK, NoDeadlock

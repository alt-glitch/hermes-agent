# AppInstanceNew

TLC reached 43 states and 60 steps. The chart draws 20 states and 20 arrows.
The chart does not draw 6 steps that stay in one chart state.
The view hides 8 steps, so the chart does not draw them.
The step A unlinks SingletonLock changes Launch A and Lock at the same time.
The step B unlinks SingletonLock changes Launch B and Lock at the same time.
The step A retries and creates SingletonLock changes Launch A and Lock at the same time.
The step B retries and creates SingletonLock changes Launch B and Lock at the same time.

## Rules that hold
TypeOK, OneAppInstance, NoDeadlock

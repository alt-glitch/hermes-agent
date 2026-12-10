# AppInstanceOld

TLC reached 91 states and 150 steps. The chart draws 18 states and 26 arrows.
The chart does not draw 12 steps that stay in one chart state.
The view hides 28 steps, so the chart does not draw them.
The step A unlinks SingletonLock changes Launch A and Lock at the same time.
The step B unlinks SingletonLock changes Launch B and Lock at the same time.
The step A retries and creates SingletonLock changes Launch A and Lock at the same time.
The step B creates SingletonLock changes Launch B and Lock at the same time.
The step A creates SingletonLock changes Launch A and Lock at the same time.
The step B retries and creates SingletonLock changes Launch B and Lock at the same time.

## OneAppInstance breaks
The shortest path has 10 steps:
0. Launch A launching, Launch B launching, Lock SingletonLock names a zombie
1. A is refused the lock: Launch A refused: owner answers kill(pid, 0), Launch B launching, Lock SingletonLock names a zombie
2. B is refused the lock: Launch A refused: owner answers kill(pid, 0), Launch B refused: owner answers kill(pid, 0), Lock SingletonLock names a zombie
3. A reads the lock's owner: Launch A refused: owner answers kill(pid, 0), Launch B refused: owner answers kill(pid, 0), Lock SingletonLock names a zombie
4. A sees state Z: stale: Launch A judged the owner a zombie, Launch B refused: owner answers kill(pid, 0), Lock SingletonLock names a zombie
5. B reads the lock's owner: Launch A judged the owner a zombie, Launch B refused: owner answers kill(pid, 0), Lock SingletonLock names a zombie
6. B sees state Z: stale: Launch A judged the owner a zombie, Launch B judged the owner a zombie, Lock SingletonLock names a zombie
7. A unlinks SingletonLock: Launch A removed SingletonLock, Launch B judged the owner a zombie, Lock no SingletonLock
8. A retries and creates SingletonLock: Launch A primary: owns the user data dir, Launch B judged the owner a zombie, Lock SingletonLock names A
9. B unlinks SingletonLock: Launch A primary: owns the user data dir, Launch B removed SingletonLock, Lock no SingletonLock
10. B retries and creates SingletonLock: Launch A primary: owns the user data dir, Launch B primary: owns the user data dir, Lock SingletonLock names B

## Rules that hold
TypeOK, NoDeadlock

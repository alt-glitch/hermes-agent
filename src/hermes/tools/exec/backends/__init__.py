"""Where commands run. Each module builds one backend with `create(policy, setup)`; the table that
names them is `hermes.tools.exec.policy.BACKENDS`.

- `_base`: the `Backend` and `Job` protocols, `Capabilities`, `FileJob` (a background process
  observed through files inside a remote environment) and the backend errors.
- `local`: bash on this host. `docker`, `ssh`, `singularity`: bash through their command-line
  clients. `modal` (direct SDK and the managed gateway), `daytona`, `vercel`: bash through an SDK
  reached only via the package provisioner.
"""

from hermes.tools.exec.backends._base import (
    Backend,
    BackendDegraded,
    BackendError,
    BackendMissing,
    Capabilities,
    FileFetchError,
    FileJob,
    Job,
)

__all__ = ["Backend", "BackendDegraded", "BackendError", "BackendMissing", "Capabilities", "FileFetchError", "FileJob",
           "Job"]

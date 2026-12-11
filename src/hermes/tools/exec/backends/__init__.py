"""Where commands run. Each module builds one backend with `create(policy, setup)`; the table that
names them is `hermes.tools.exec.policy.BACKENDS`.

- `contract`: the `Backend` and `Job` protocols, `Capabilities`, `FileJob` (a background process
  observed through files inside a remote environment) and the backend errors.
- `local`: bash on this host. `docker`, `ssh`, `singularity`: bash through their command-line
  clients. `modal` (direct SDK and the managed gateway), `daytona`, `vercel`: bash through an SDK
  reached only via the package provisioner.
"""

from hermes.tools.exec.backends.contract import (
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

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["daytona", "docker", "local", "modal", "singularity", "ssh", "vercel"]

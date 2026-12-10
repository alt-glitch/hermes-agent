"""Facts about the machine running this Python process: `hermes_core.platform` for OS, architecture,
runtime and sessions; `facts` (CPU, memory, GPUs), `products`, `summary`, `cuda_driver` and
`gpu_adapters` for the hardware inventory."""

from hermes_core.platform import interactive_session, machine_name, windows_session_id

__all__ = ["interactive_session", "machine_name", "windows_session_id"]

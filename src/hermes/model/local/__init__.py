"""Local models: the managed llama.cpp runtime, its model library and the curated catalog.

`service.LocalModels` is what a surface drives (the desktop's Local Models page through the RPC server);
the modules under it are the pieces it is made of: `hardware` (what this machine can hold), `fit` and
`catalog` (what runs here and at what window), `library` (the machine's model files), `transfer`
(resumable downloads), `engine` (llama.cpp through pm), `server` (the supervised router and its
`server.json`), `jobs` (long work with progress), `hub` (Hugging Face search).
"""

__all__ = ["catalog", "engine", "fit", "hardware", "hub", "jobs", "library", "server", "service", "transfer"]

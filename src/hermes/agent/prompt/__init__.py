"""The system prompt: one pure function per section, assembled into a `PromptSnapshot`.

- `build`: `build(inputs, extras) -> PromptSnapshot`, the section order and inclusion rules.
- `facts`: `Facts`, every derived input a section reads (tools, zone, backend, host facts).
- `identity`: SOUL.md or the default identity, the docs paragraph, the Alibaba model line.
- `guidance`: behavioral blocks and their tool and model gates.
- `coding`: the coding posture (brief, workspace snapshot, operator instructions).
- `context_files`: project context discovery, and the read/truncation rules SOUL.md shares.
- `memory`: the frozen MEMORY.md / USER.md snapshot.
- `tail`: platform hint, active-profile line, session block.
- `environment`: runtime environment block and the Python toolchain probe.
- `stored`: what a stored prompt says about the runtime it was built for (resume, `sessions repair-prompts`).
- `texts`: the fixed prose the model reads.
- `size`: schema and skill byte attribution shared by prompt-size and /context.
- `types`: `PromptInputs`, `PromptSection`, `PromptSnapshot`.

Import the module you need. The root exports only what a home is seeded with: `DEFAULT_IDENTITY`
(the SOUL.md a new home gets) and `SEEDED_SOULS` (earlier seeds that it replaces).
"""

from hermes.agent.prompt.texts import DEFAULT_IDENTITY, SEEDED_SOULS

__all__ = ["DEFAULT_IDENTITY", "SEEDED_SOULS"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["build", "coding", "environment", "facts", "personality", "size", "stored", "types"]

"""The system prompt: one pure function per section, assembled into a `PromptSnapshot`.

- `build`: `build(inputs, extras) -> PromptSnapshot`, the section order and inclusion rules.
- `facts`: `Facts`, every derived input a section reads (tools, zone, backend, host facts).
- `_identity`: SOUL.md or the default identity, the docs paragraph, the Alibaba model line.
- `_guidance`: behavioral blocks and their tool and model gates.
- `_coding`: the coding posture (brief, workspace snapshot, operator instructions).
- `_context_files`: project context discovery, and the read/truncation rules SOUL.md shares.
- `_memory`: the frozen MEMORY.md / USER.md snapshot.
- `_tail`: platform hint, active-profile line, session block.
- `environment`: runtime environment block and the Python toolchain probe.
- `_texts`: the fixed prose the model reads.
- `types`: `PromptInputs`, `PromptSection`, `PromptSnapshot`.

Import the module you need. The root exports only what a home is seeded with: `DEFAULT_IDENTITY`
(the SOUL.md a new home gets) and `SEEDED_SOULS` (earlier seeds that it replaces).
"""

from hermes.agent.prompt._texts import DEFAULT_IDENTITY, SEEDED_SOULS

__all__ = ["DEFAULT_IDENTITY", "SEEDED_SOULS"]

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
- `threats`: the injection scanner for text entering the prompt.
- `texts`: the fixed prose, byte-for-byte the old text.
- `types`: `PromptInputs`, `PromptSection`, `PromptSnapshot`.

Import the module you need; this package imports nothing.
"""

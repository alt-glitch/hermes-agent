# Standard modules with comments stripped, for statechart only

`statechart` reads SANY's XML with a small tokenizer that breaks on `<<`/`>>` inside the
standard modules' comments (`Cannot read properties of undefined (reading 'tag')`). These are
tla2tools' `Sequences.tla` and `FiniteSets.tla` with every `(* ... *)` comment removed and
nothing else changed. TLC (`formal/run.sh`) uses the real standard modules; only a statechart run
of a spec that EXTENDS Sequences or FiniteSets copies these next to a scratch copy of the spec.

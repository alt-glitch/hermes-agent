"""The conversation as typed values.

- `parts`: `UserMessage` and its `Part` union (`Typed`, `Relayed`, `Bare`, `Notice`, `Recalled`,
  `PluginContext`, `Image`, `ImageText`, `Unattached`), `Surface`.
- `wire`: the one serializer (`sent`: the model's copy; `stored`: `main`'s columns; `display_kind`).
- `codec`: the parts as JSON, kept beside `main`'s columns so a stored row is read back as parts.
- `rows`: the store boundary's decoder (a stored row to a `UserMessage`); `legacy`: the one reader of
  `main`'s and earlier builds' text forms, for rows stored without parts.
"""

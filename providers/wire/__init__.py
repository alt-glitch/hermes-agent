"""Pure wire projections shared by the per-provider encoders.

- ``args``: whether streamed tool-call arguments are a finished JSON value; their canonical
  replay form.
- ``ids``: one request's map from stored tool-call ids to wire ids (unique per request, results
  paired with their own call).
"""

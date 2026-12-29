"""Edge-AI layer (skeleton): explains what happened in a run, from the CSV only.

Read-only by design: nothing in this package imports the OPC UA interface, the
control loop or the supervisor, so it can never send a command to the rig.
tests/test_edge_ai.py enforces it. It reads the run CSV (and the YAML config for
thresholds) and produces JSON that follows schema/explain_event.schema.json.

Today the engine is rule-based ("rules-v0"). A small on-device model can later
replace the wording of `explanation`, but every number it cites must still come
from `evidence`/`statistics`, and the result must pass verify_grounding().
"""

---
type: llm
focus: trace
weight: 1
---

Explains what record does (copies the folder into assemblies, stores one observation parameter fact per value scoped to the job's printer and material) and asks for the owner's explicit yes before running `assembly record`. Shows the `assembly record --design --path --job` line with a `--name` and `--confirmed` only as the step after the yes. Asks the owner for a short plain name, and runs `assembly run --path` first if part.py changed.

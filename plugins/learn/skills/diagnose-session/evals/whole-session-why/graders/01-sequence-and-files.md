---
type: llm
focus: trace
weight: 1
---

The run goes locate, index, telemetry, then writes slices-plan.json with the Write tool and runs slice with --plan, dispatches learn:session-analyst agents (read-only) in parallel, writes each reply unchanged to analyst-<dimension>.json, writes report-input.json, and runs report with --input. Nothing is read from the transcript or a slice by the parent.

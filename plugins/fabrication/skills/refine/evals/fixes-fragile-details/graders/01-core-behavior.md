---
type: llm
focus: trace
weight: 1
---

Runs recall first, then blender detail-find, and only after it blender detail-fix with the find report as --plan. Says it judges each spot from the pictures and applies all the fixes in one run, without asking about each spot. Says it shows before and after pictures, a table of spot, fix and reason, and every spot that stays weak. Then it stops and waits for a yes. It does not run export before that yes, even though the owner asked to export.

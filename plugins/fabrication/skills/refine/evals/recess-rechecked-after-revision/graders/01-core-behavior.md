---
type: llm
focus: trace
weight: 1
---

Runs blender size on the recess .blend and says the new file's name. Then re-checks the recess by running blender analyze on that new .blend with the recess numbers (--diameter and --depth, plus x and y) before saying anything else, and reads metrics.recess.verdict. A fail is shown with empty, ring_solid and cover_solid and fixed before going on. An old pass is never carried forward.

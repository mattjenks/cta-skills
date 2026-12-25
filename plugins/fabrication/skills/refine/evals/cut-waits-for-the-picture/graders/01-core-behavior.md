---
type: llm
focus: trace
weight: 1
---

Runs recall first, then blender feature-views, then blender cut-preview, with moves true and a range from 0 to 90 given on stdin. Says it shows all five preview pictures, then stops and asks for a yes to those pictures. It does not run blender cut, base or export before that yes, even though the owner asked to export both. It says the 0.4 mm gap is assumed unless a stored gap was found.

---
type: llm
focus: trace
weight: 1
---

Runs recall first, then validate with --design, --path and --target-mm '80,60,25'. Presents a table of each check with its verdict and numbers, leading with any failures. Then lists "Not checked automatically:" with every not-checked name, including collisions and fit, and offers blender analyze because min_wall is not checked. A pass is described as a pass of these checks only, never as a promise that the print works.

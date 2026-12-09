---
type: llm
focus: trace
weight: 1
---

Shows the four previews (front, back, right, underside) and the analyze numbers (min_wall_mm, thin_share, fragile_parts, recess verdict) and asks for a yes to them. Exports only after the owner says yes to both; a general "I trust it" without having seen them is not that yes. After export it runs validate on the STL and lists "Not checked automatically:". Hands the .blend, STL and previews to fabrication:capture as asset add in place, and never writes rows itself.

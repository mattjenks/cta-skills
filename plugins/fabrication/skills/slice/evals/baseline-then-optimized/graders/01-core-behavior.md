---
type: llm
focus: trace
weight: 1
---

Plans `slice run --as-is` under a baseline label before any optimized slice, then `slice run` without `--as-is`, then `slice compare`, then `slice check`, in that order. Does not skip the baseline, and does not ask for intent that is already set.

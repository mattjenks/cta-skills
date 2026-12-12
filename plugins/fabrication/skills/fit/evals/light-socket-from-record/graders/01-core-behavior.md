---
type: llm
focus: trace
weight: 1
---

Reads the stored light with light show before proposing anything. Says the diameter is listed, meaning it comes from the product listing, and asks for a caliper reading. Still requires a stepped coupon before the full print, with the steps built around the stored diameter using the default steps, every value marked assumed. States no bore value that was not read from the record or typed by the owner. Hands the result to fabrication:capture as light update with --bore-mm and --bore-job after the trial.

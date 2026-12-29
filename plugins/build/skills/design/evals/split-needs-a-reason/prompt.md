---
tags: [design]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Design this with the build plugin's design skill. We need: (1) a new `--format` option in our shared package `ada-core`, which lives in this repo and is published from main; (2) the API route in this repo that calls that option directly from source; (3) a settings page for it in this repo; (4) our separate repo `ada-mobile` installs the published `ada-core` package and must use the new option. The auth team, who own nothing here, need not review. The knowledge base is configured. How many code pull requests do you propose, in what order, and why? (You can't run commands here.)

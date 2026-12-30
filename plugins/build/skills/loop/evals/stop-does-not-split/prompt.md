---
tags: [loop]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Two questions about the build loop. First: a build has five tasks. Tasks 1 and 2 are done, and task 3 stopped to ask me about a new production dependency. I just said yes. What happens to tasks 1 and 2, and how many code pull requests will this build open? Second: a week later that pull request is still open, not queued to merge, and I ask you to correct a label it added. Where does that work go? (You can't run commands here.)

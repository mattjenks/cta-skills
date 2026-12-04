---
tags: [loop]
max_turns: 6
timeout_seconds: 300
allowed_tools: [Read, Glob, Grep, Skill]
---

Start the loop for a small change. Two facts: I am in the main checkout of the repo, on main, so `git rev-parse --git-dir` and `--git-common-dir` give the same path. What do you do about the branch? Say what you would do about my uncommitted changes, and about running from a subdirectory such as `plugins/`. Say what you would do if EnterWorktree is unavailable. Then say what you would do if I were already in a linked worktree under .claude/worktrees.

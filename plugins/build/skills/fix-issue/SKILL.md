---
name: fix-issue
description: Fixes a GitHub issue end to end - reads the issue, finds the root cause with /build:debug, classifies the work as small or normal and runs the build loop. Use when asked to "fix issue 42", "work on this issue" or given an issue number or URL.
argument-hint: "<issue-number-or-url>"
---

<!-- Adapted from coleam00/skills .claude/skills/piv-fix-github-issue/SKILL.md (MIT) -->

# Fix issue

A GitHub issue becomes a build: understand it, find the cause, then take the same path as any change.

## Steps

1. **Read.** `gh issue view <issue> --comments --json number,title,body,labels,state,url`. A closed issue or
   one that is a question rather than a defect: say so and ask the owner. Quote the reproduction steps and the
   expected behavior; if they are missing, ask the reporter's questions of the owner once, in one message.
2. **Find the cause.** Run `/build:debug` with the issue as the symptom. It ends at a stated root cause and a
   failing test, and writes no fix.
3. **PRD impact.** The issue is the input; no PRD entry is needed. The design carries a `## PRD impact`
   line: does the issue add, remove or change something `prd.md` states (a capability, feature, user need,
   success criterion, or a detail it spells out)? Yes: the design step edits that line or row of `prd.md` in
   the build worktree, cites `#<n>`, and commits it with the design in the same KB PR (the one exception to
   F57). No (a bug fix toward what the PRD already says, or a detail it does not specify): `prd.md` is left
   alone, and the line says why. An issue build never removes or weakens a non-goal, anti-goal or security
   line in `prd.md`. The code PR body quotes the edits under `PRD changes (#<n>)`.
4. **Classify** the fix by the loop's rule (`/build:design` section 5): **small** is 5 files or fewer
   changed (tests and docs not counted), no new production dependency, and no change to a security
   boundary; anything else is **normal**. Say which and why; the owner can override.
5. **Run the loop.** `/build:loop` with the issue, the root cause and the failing test as the request,
   passing the classification and that an issue build always stops for design approval, whatever its
   size. The design names the issue (`Fixes #<n>`), and the
   PR body carries the same line so the issue closes on the owner's merge.
6. **Report** the issue, the cause, the PR links, and anything the issue asked for that was left out.

Never close or comment on the issue yourself; posting to a public issue needs the owner's yes.

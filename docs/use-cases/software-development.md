# Build software

Take an idea to a merged pull request. First you agree what to build and why. Then CTA designs it, builds it with
tests first, scans for security problems and reviews the branch. You approve the requirements and the design of
larger changes, and you merge the PR.

**Plugins:** `core`, `plan`, `build`.

## Before you start

1. Set up a knowledge base with [`/core:init-kb`](assistant-setup.md#2-create-your-knowledge-base). Requirements,
   designs and build records are stored there. The build stops without one.
2. Install the plugins:

   ```text
   /plugin install plan@cta
   /plugin install build@cta
   ```

3. Run `/build:doctor`. It lists missing tools and offers to install the ones it can.
4. Optional: [write your principles](assistant-setup.md#4-write-your-principles). The planning and build skills
   follow them.

## Which skill to start with

| You have | Start with |
|---|---|
| A rough idea | `/plan:brainstorm` |
| A clear idea for a new project | `/plan:prd` |
| A change to make | `/build:loop <what to build>` |
| A GitHub issue | `/build:fix-issue <number>` |
| A bug with no known cause | `/build:debug <symptom>` |
| A repo you do not know | `/build:prime` |
| A pull request to review | `/build:review-pr <number>` |

## Phase 1: Plan what to build

Do this before any design or code. It produces an approved requirements document (PRD) that the build works from.
For a small change to an existing project, go to [phase 2](#phase-2-design-and-build).

### 1. Talk it through

```text
/plan:brainstorm a tool that tracks library loans
```

Claude asks one question at a time about the problem, the users, what success looks like and what to leave out. Say
"just guess" to have it propose an answer.

When the idea is clear, Claude says it back to you. Confirm it is ready, and you get a summary with any open
questions. This step writes no file.

### 2. Write the PRD

In the same session, give the project a short name:

```text
/plan:prd library-loans
```

Claude writes `prd.md` in your knowledge base. It marks anything you have not settled as `TBD — needs owner`.

### 3. Approve it

| Check | Look for |
|---|---|
| Success criteria | Each one can be measured. |
| Non-goals | What you chose to leave out is written down. |
| Requirements | Each has an ID, such as `F1`. Designs refer to these IDs. |
| Open questions | You can live with what is still open. |

Ask for changes until it is right, then approve it. Claude opens a PR in your knowledge base. Merge that PR so the
build can use the PRD.

To change the plan later, run `/plan:prd library-loans` again. It edits the same document and keeps the IDs.

## Phase 2: Design and build

```text
/build:loop build the first part of library-loans
```

The design step reads the PRD and covers everything you asked for in one build. To build only a part, name the part.
See [how many pull requests you get](#how-many-pull-requests-you-get).

The loop works in its own git worktree, so your main checkout stays as it is. It runs these steps in order:

| Step | Skill | What happens |
|---|---|---|
| 1 | `/build:prime` | Reads the repo. |
| 2 | `/build:design` | Asks what you want, compares approaches and writes the design. |
| 3 | `/build:plan` | Splits a normal change into tasks and records which depend on each other. A reviewer approves the plan. |
| 4 | `/build:implement` | Builds each task with tests first, then commits and pushes. Independent tasks run in parallel, and all of them land in one PR. |
| 5 | `/build:secure` | Runs Semgrep, Gitleaks and a dependency audit. |
| 6 | `/build:review` | Reviews the whole branch once, with at most two fix rounds. Runs the tests the change affects. |
| 7 | `/build:pr` | Opens the code PR and the knowledge-base PR, then reads the CI result. |

Your pull-request CI runs the full test suite. If the repo has no CI that does this, `/build:review` runs the full
suite on your machine and says why.

The size of the change decides where the loop stops for you:

| Size | Rule | You approve before the PR |
|---|---|---|
| Small | 5 files or fewer (tests and docs not counted), no new production dependency, no security boundary | Nothing |
| Normal | Everything else | The design |

A build from a GitHub issue always stops for design approval. A new production dependency, a missing scanner or
a blocked task also stops the loop.

### How many pull requests you get

You get one code PR per build, however many tasks it has. A PR is for your approval of finished work. Tasks end in
commits, and the loop asks its questions in the session. In a build with several tasks, **Changes by task** in the
PR lists the commits for each one.

The design proposes more than one PR only when:

- a part must be merged, released or deployed before the next can be built or tested;
- someone must approve or roll back a part on its own;
- the repo's rules require it, or the work is in another repo;
- you ask for it.

You approve any split with the design. A fix to a PR that is still open goes into that PR.

## Phase 3: Decide at the pull request

Read **Open findings**, **Closed by review**, **Known gaps** and **New waivers** in the PR. Then merge it or ask
for changes. CTA never merges.

The PR also lists **Proposed requirements** that the PRD lacks. Add the ones you want with `/plan:prd`.

## Fix a GitHub issue

```text
/build:fix-issue 42
```

This finds the root cause, writes a failing test and hands both to the loop. The PR closes the issue when you
merge it.

## Use one step on its own

| Say | Skill |
|---|---|
| "commit this" | `/build:commit` makes one conventional commit and does not push. |
| "does it pass?" | `/build:validate` runs the repo's tests, type checks and lint. |
| "scan this branch" | `/build:secure` runs the security scanners. |
| "how did that build go?" | `/build:retro` compares the plan with what happened. |

## More detail

- [Commit gate and waivers](../commit-gate.md): what blocks a commit and how to waive a finding.
- [Skill list](../skills.md#plan): every `plan` and `build` skill.

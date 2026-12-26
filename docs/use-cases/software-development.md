# Build software

Take a change from idea to pull request. CTA writes the design, builds with tests first, scans for security
problems and reviews the branch. You approve the design of larger changes and merge the PR.

**Plugins:** `core`, `plan`, `build`.

## Before you start

1. Set up a knowledge base with [`/core:init-kb`](assistant-setup.md#2-create-your-knowledge-base). Designs, plans
   and build records are stored there. The build stops without one.
2. Install the plugins:

   ```text
   /plugin install plan@cta
   /plugin install build@cta
   ```

3. Run `/build:doctor`. It lists missing tools and offers to install the ones it can.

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

## A typical build

### 1. Shape the idea (new projects)

```text
/plan:brainstorm a tool that tracks library loans
/plan:prd library-loans
```

`brainstorm` asks one question at a time and writes no file. `prd` writes what the product does and why, waits
for your review, then opens a PR in your knowledge base.

### 2. Run the loop

```text
/build:loop add CSV export to the reports page
```

The loop works in its own git worktree, so your main checkout stays as it is. It runs these steps in order:

| Step | Skill | What happens |
|---|---|---|
| 1 | `/build:prime` | Reads the repo. |
| 2 | `/build:design` | Asks what you want, compares approaches and writes the design. |
| 3 | `/build:plan` | Splits a normal change into tasks. A reviewer approves the plan. |
| 4 | `/build:implement` | Builds each task with tests first, then commits and pushes. |
| 5 | `/build:secure` | Runs Semgrep, Gitleaks and a dependency audit. |
| 6 | `/build:review` | Reviews the whole branch once, with at most two fix rounds. |
| 7 | `/build:pr` | Opens the code PR and the knowledge-base PR. |

The size of the change decides where the loop stops for you:

| Size | Rule | You approve before the PR |
|---|---|---|
| Small | 5 files or fewer (tests and docs not counted), no new production dependency, no security boundary | Nothing |
| Normal | Everything else | The design |

A build from a GitHub issue always stops for design approval. A new production dependency, a missing scanner or
a blocked task also stops the loop.

### 3. Decide at the pull request

Read **Open findings**, **Closed by review**, **Known gaps** and **New waivers** in the PR. Then merge it or ask
for changes. CTA never merges.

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
- [Skill list](../skills.md#build): every `build` skill.

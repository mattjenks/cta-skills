# Parallel tasks

How the controller runs independent tasks at the same time and combines them into one branch and one PR. The
**build worktree** is the code repo folder where the build runs. Each parallel task gets a **task worktree**
of its own.

## Fresh code

Run this in the build worktree before research in `/build:plan`, and before each dispatch in `/build:implement`.

1. `git status --porcelain` prints nothing, and the branch is the build branch.
2. `git fetch origin`. With no remote, skip steps 2 to 4. If the fetch fails, say so in the ledger or plan and
   carry on with the code at hand.
3. If `git merge-base --is-ancestor origin/<default branch> HEAD` fails, the build branch is behind. Run
   `git merge --no-edit origin/<default branch>`. On a conflict, run `git merge --abort`, carry on with the
   current code, note it in the ledger or plan, and tell the owner once.
4. When the merge brought changes, read `git diff --stat ORIG_HEAD HEAD`. If a file that an unfinished task
   names has changed, compare the task with the new code. Correct a stale line number, name or `Depends on:`
   line in the plan, with a dated line in its closing list of changes. If the change breaks the design, stop and tell
   the owner.

## Start

A task that is the only one running and the only one ready is built in the build worktree, as usual. For two or
more:

1. Run "Fresh code" once for the group.
2. For each ready task, cut a worktree from the build branch's current head, so it holds every finished task:
   `git worktree add -b <build-branch>-task-<n> <main-checkout>/.claude/worktrees/<build>-task-<n> <build-branch>`.
   `git check-ignore` must show the folder ignored; otherwise put it beside the main checkout.
3. Install what the tests need there with the repo's own setup command. Never copy a file that holds secrets.
   If the tests cannot run in a task worktree, run that task alone in the build worktree.
4. In the ledger, record the task's `base` (the head it was cut from), and its worktree path and branch in the
   notes. A resumed session finds the work from these.
5. Write the briefs from the build worktree. Dispatch the builders in one message, each with its own task
   worktree as the repo path.

A task that becomes ready while others run starts the same way, in a task worktree cut from the build branch as
it is then.

## While they run

The per-task steps in `SKILL.md` apply to each task separately. Run the review package, fix loop, validate and
dependency check in the task worktree (`workspace.py package -C <task-worktree> PLAN BASE HEAD --out <workspace>`), over the task's own
`base..head`. Tasks need not wait for each other between steps. A task that waits for the owner (`BLOCKED`,
a production dependency) holds back only itself and the tasks that depend on it.

Only the controller writes the ledger, and only the controller pushes. It pushes the build branch and never a
task branch.

## Combine

The controller does this after a task's dependency check, in place of that task's push. Combine one task at a
time.

1. In the task worktree, merge the build branch: `git merge --no-edit <build-branch>`. Nothing to merge: go
   to step 4.
2. **On a conflict,** send the task's builder both tasks' brief paths. It keeps the behavior of both, runs
   both tasks' tests and commits the merge. Write `git show --remerge-diff <merge-sha>` to the workspace, and
   have a sonnet reviewer check it against both briefs with `re-review-prompt.md`. This is not a fix round.
   If the two tasks need opposite behavior, the plan is wrong: stop and tell the owner.
3. Run `/build:validate` in the task worktree with this task's tests and the tests of every task combined
   since its `base`. A clean merge can still break behavior. A FAIL goes back to the builder as a fix round.
   Run the dependency check again on any fix commit.
4. In the build worktree: `git merge --ff-only <task-branch>`. If it refuses, the build branch moved: repeat
   from step 1.
5. Push the build branch and update the ledger as in `SKILL.md`. `head` is the task's last commit before step
   1, so `base..head` still shows this task alone. Note a conflict as `missed overlap: Task <n>, <file>`.
6. `git worktree remove <task-worktree>`, then `git branch -d <task-branch>`. If either refuses, keep it, read
   why, and note it in the ledger. Never force it.

The build is finished only when every task is `done` and no task worktree of this build is left. The build
branch then holds all the work, and `/build:pr` opens one PR from it.

## Resume

For each row that is not `todo` or `done`, look at the worktree in its notes before dispatching anything.
Committed work continues from its next step. For uncommitted work, send a builder to that worktree to finish it.

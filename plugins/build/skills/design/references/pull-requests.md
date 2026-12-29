# Tasks, stops and pull requests

Read before you split work, and before you open a pull request. These are three separate things:

| Thing | What it is for | It ends with |
|---|---|---|
| **Task** | One builder can build it and test it. Independent tasks run in parallel. | A commit on the build branch |
| **Stop** | The owner answers a question: the design, a new production dependency, a blocked task. | An answer in the session |
| **Pull request** | A person approves finished work before it merges. | A merge |

A task gets no pull request. A stop gets no pull request and does not split the work. After the answer, the
build carries on in the same branch.

## One build, one pull request

Everything the owner asked for goes in one build, one branch and one code pull request. Each extra one adds a
CI run, a review, a wait in any merge queue and often a release. The knowledge-base pull request holds the build
record and is separate because it is another repo.

## When to split

Split only for one of these reasons, and name the reason:

1. **It must land first.** The next part cannot be built or tested until this one is merged, released or
   deployed. Examples: a package that another repo installs, a migration that must finish in production, a CI
   workflow that runs only from the default branch.
2. **It needs its own approval.** A person must be able to approve, reject or roll back this part while the rest
   goes ahead. Name the person or team and what they decide.
3. **The repo requires it.** Its contributing guide, `CLAUDE.md` or a merge check says so, for example a size
   limit or migrations on their own.
4. **It is in another repo.**
5. **The owner asks for it.**

These are not reasons:

- the number of tasks, or tasks that run in parallel;
- one task that uses another's code: `Depends on:` orders them inside the branch;
- a part that is useful alone, or that sits in another component or layer;
- a principle about delivering work in small usable parts: it shapes the groups of tasks;
- a review of a task, or a stop the owner answered;
- a large diff. Say the expected size in the design so the owner can ask for a split. Commits by task keep a
  large pull request readable.

## How to split

- Use the fewest pull requests the reasons allow. Parts with no reason of their own go in the first one that can
  hold them.
- Each pull request is its own build. Builds that do not wait for each other can run at the same time, each in its
  own worktree.
- A build that waits starts when the thing it waits for has landed. Record it in `backlog.md` with what it waits for.

## Work on an open pull request

A correction or addition to work in an open pull request goes on that branch and updates that pull request.
Open a new one when the first is merged, closed or in a merge queue, or when the new work is unrelated.

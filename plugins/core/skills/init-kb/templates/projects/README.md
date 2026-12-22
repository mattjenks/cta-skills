# Projects

A project is work with an outcome. Each project is a folder, `projects/<slug>/`, holding:

| File | Purpose |
|---|---|
| `design.md` | What is being built and why: goals, approach, decisions, what is out of scope |
| `prd.md` | One row per requirement, with an id, the requirement and its status; grows into the product requirements document written by `plan:prd` |
| `backlog.md` | Ideas and follow-ups that are not part of the current plan |
| `builds/<YYYY-MM-DD>-<topic>/` | One folder per build run, described below |

A new requirement is a row in `prd.md`, added by `plan:prd`; a build proposes requirements in its design and never writes them.

## Build folders

Each `builds/<YYYY-MM-DD>-<topic>/` folder holds the record of one build run:

| File | Purpose |
|---|---|
| `<topic>-design.md` | What this build is for and how: approach, accepted gaps, proposed requirements |
| `<topic>-plan.md` | The build's ordered tasks to deliver the design, small enough to review one at a time (Normal changes only) |
| `progress.md` | Where the run stands: steps done, in flight and blocked |
| `security.json` | Security findings with a status for each: `open`, `fixed`, `waived`, `proposed-false-positive`, `false-positive` or `accepted-risk`. Only the scan writes `waived`, from `.cta/waivers.toml`. The builder only proposes a false positive; `/build:review` closes it as `false-positive` with a reason and `closed_by: review`. An accepted risk stays `open`, and the owner merges with it listed |
| `retro.md` | What went well, what did not, and what to change next time |

## Conventions

- Use lowercase, hyphenated slugs for project folders.
- Link each project from the area it touches.
- Finished projects stay in place with their status noted at the top of `design.md`.

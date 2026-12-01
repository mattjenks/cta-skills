# learn

The CTA learn stage. It reads the local telemetry, writes a weekly report on how your skills
performed, and records your decision on each recommendation in it.

## Install

```text
/plugin marketplace add mattjenks/cta-skills
/plugin install learn@cta
```

## Requirements

- `uv` on your `PATH`; every script runs as `uv run --script`.
- `gh`, authenticated, to file issues.
- `gitleaks`, for `learn:decide`: it scans an issue body before filing and refuses on a hit or when
  the scan cannot run.
- The telemetry stack from [`telemetry/README.md`](../../telemetry/README.md) running, so Prometheus
  and Loki have data. With the stack down the report is still written and says "No data".
- The Claude desktop app, for `learn:schedule` only.
- The `claude` CLI on your `PATH`, for
  `learn:ablate` only.

## Skills

| Skill | What it does |
|---|---|
| `learn:report` | Drafts the report from telemetry, writes the prose for each recommendation, renders markdown, HTML and JSON into the local reports folder. Takes an optional date. |
| `learn:decide` | Records accept, defer or reject for a recommendation ID such as `2026-11-23-R2`. Accept files a GitHub issue; a reject needs a reason and is remembered so the idea is not suggested again. Deciding the same ID twice shows the first decision and changes nothing. |
| `learn:deliver` | Optionally emails the report to the configured address. With no address it raises a notification (`skipped`); with no mail tool, or on a failed send, it raises one too (`fallback`). Both point at `/cta-reports`. The result is recorded locally and the next report lists a fallback under Run errors. |
| `learn:schedule` | Creates or updates the desktop scheduled task `cta-weekly-report`, Mondays 07:00 local time, which runs `learn:kb-audit`, then `learn:rules-drift`, then `learn:report`, then `learn:deliver`. Safe to run again. |
| `learn:kb-audit` | Checks the knowledge base and always-loaded memory for state facts that stopped being true. Each claim is filed as confirmed, contradicted or unsupported in the ledger. It reads only, and the reading happens in a subagent that has no shell and no write tools. |
| `learn:rules-drift` | Checks the rules and skill files in your personal repos and the KB (CLAUDE.md, AGENTS.md, rules, skills) for claims the repo no longer matches, such as a path, command or script that moved. Claims that no longer match are filed as false, and claims it could not verify as unclear, in the ledger. It reads only, and the reading happens in a read-only subagent. |
| `learn:kb-fix` | Attended. Works through the audit's findings in batches: replaces contradicted lines in a KB worktree and opens a pull request, and asks about unsupported claims. It edits auto-memory only on your yes in chat. Never runs from the weekly task. |
| `learn:diagnose-session` | Attended. Explains why one of your personal sessions went slow, cost a lot, repeated itself or went wrong, with a cited `report.md`. Reports only; it never fixes. |
| `learn:ablate` | Attended. Measures whether the always-loaded instructions (`CLAUDE.md`, `AGENTS.md`, rules files and the CTA context) still earn their place: runs one real task of yours with the layer intact and stripped, grades every rule blind, and reports load-bearing, followed anyway, ignored, noise, untested and unfalsifiable rules. It spends real usage, so a dry run shows the estimate and ceiling first and the real run needs `--approved <nonce>`. Never runs from the weekly task. |

`learn:report`, `learn:deliver` and `learn:decide` write only to the local reports folder and run no git. `learn:decide` files a GitHub issue on accept and logs every decision locally; it opens no pull request. `learn:kb-audit` and `learn:rules-drift` write only their ledgers. `learn:kb-fix` opens a pull request for the KB changes and writes auto-memory only on your yes.

## Session diagnosis

`learn:diagnose-session` answers one question about one of your personal sessions: why it was slow, why it cost
a lot, why it repeated work, or why it went wrong. It starts from your question. A vague complaint gets one
question to scope it; with no one to ask, it stops and writes the question down.

The flow runs scripts that hold no message bodies, then read-only analysts. `diagnose.py` builds a body-free
index and per-session telemetry, cuts the slices the analysts need, and writes the cited report. Five dimensions
can run: `cost-time`, `repeated-work`, `stumbles`, `plan-adherence` (only with a plan or ledger you name) and
`skill-timeline`. Each analyst is `learn:session-analyst`, which has Read, Grep and Glob only, no Bash and no
write tools.

Output goes to `<reports_dir>/diagnoses/<session-id>/`: `index.tsv`, `summary.json`, `telemetry.json` and
`report.md`. Slices are raw excerpts, and the slices are deleted once the report is written: `report` removes the
`slices/` folder, the `analyst-<dimension>.json` replies, `slices-plan.json` and `report-input.json`. The folder is private: directories are 0o700 and files 0o600. The folder cannot
sit inside the KB or a repo: it is refused there, because slices copy raw bodies, secrets included.

The diagnosis is attended, local only and read-only on `~/.claude/projects`; session files are never modified.
Sessions outside the personal repos, and sessions started in a subfolder, are refused, and the refusal names no folder and no working directory. Missing
telemetry is stated as "not available", never as zero. Cost numbers come from the last 30 days of telemetry, so
an older session shows none. Near-duplicate repeats are not detected; only repeats of the same call are counted.

Nothing runs it weekly. It is not part of the weekly task; it runs only when you invoke it.

## KB audit

The weekly task runs `learn:kb-audit` first. Its findings reach the report as Stale rules items. A failed audit is noted in one line and does not stop the report.

`learn:kb-audit` reads the files named by `[learn.kb_audit] files` in the KB, plus the always-loaded persona and context files, and the auto-memory of each personal repo. It skips `DECISIONS.md` and `inbox.md`, and any symlink. Evidence from a branch that has not merged yet does not count. Each claim is checked against the newest mention in the KB and the personal repos.

The ledger is `kb-audit.json` with a readable copy `kb-audit.md`, both in the reports folder. The Markdown copy lists the current state of each file, the findings and a log of every run.

`learn:kb-fix` works from that ledger. Its KB edits go to a worktree on a `kb-fix/<date>` branch, and it opens a pull request for you to review. It never touches the live KB checkout or the default branch.

The audit adds these items to the Stale rules section of the report. Each names a file and a line, and never quotes the claim text.

| Item | When it appears |
|---|---|
| Contradicted fact | A claim has newer evidence that disagrees. The item names the file, line, evidence file and date. |
| Unsupported count | Claims with no evidence at all, counted once for the run. |
| Context over cap | The always-loaded files together pass the session context cap. The item names the total. |
| Orphaned auto-memory | A memory folder saved under a path that no longer exists. The folder name is never shown. |
| Stale ledger | The audit has not run in the last 8 days, or never ran. |

After you change the schedule prompt or this plugin, re-run `/learn:schedule`. It updates the installed weekly task; until then the task keeps the old prompt.

## Rules drift

The weekly task runs `learn:rules-drift` between the KB audit and the report. A failed run is noted in one line and does not stop the report. Re-run `/learn:schedule` to pick up that prompt.

`learn:rules-drift` checks the rules and skill files that describe how your tools work: `CLAUDE.md`, `AGENTS.md`, `.claude/rules`, and skill files and their references, in each personal repo listed under `projects`. It also checks the KB's `CLAUDE.md` and `PREFERENCES.md`. Files over 256 KB are skipped and noted. A claim whose path, command, script, map entry or tool name no longer matches the repo is filed as false and points at the evidence line that shows the current state.

Each run checks files not checked in the last 8 days, at most 40 files. `/learn:rules-drift all` ignores the 8-day window, still with the cap of 40, so files over the cap are checked first in the next run.

| Item | When it appears |
|---|---|
| False rule | A claim no longer matches the repo. The item names the file, line, kind and evidence file and line. |
| Unclear count | Claims the checker could not verify, counted once for the run. |
| Stale ledger | The drift check has not run in the last 8 days, or never ran. |

Items never quote the rule text. Accepting a false-rule item files a GitHub issue that quotes the rule line and its evidence lines, each inside a code span.

The ledger is `rules-drift.json` with a readable copy `rules-drift.md`, both in the reports folder.

## Ablate

`learn:ablate` is an experiment on your instructions. It strips the always-loaded set (`CLAUDE.md`,
`AGENTS.md`, rules files) and the CTA context that the session hook injects, runs the same real task
in two headless arms (control with the layer intact, stripped without it), and grades every rule
blind against both. Hooks, permissions and skills are left alone, so a rule they enforce will look
followed anyway. You give the task; the skill refuses a one-line or trivial one.

The headless runs are fenced. The agent gets only the tools `Read, Edit, Write, Glob and Grep`, with
`--restricted` so the file tools stay inside its worktree, `--plugin-dir` to bring back the core
plugin's hooks, no shell, no web and no MCP. The worktrees and results live under the reports folder,
never inside the repo under test, and the repo must have no uncommitted edits because HEAD is what is
tested.

It spends real usage: each run is capped by `--max-budget-usd` and a timeout. `--dry-run` prints the
estimate, the ceiling and a `NONCE:` line and spends nothing. The real run needs `--approved <nonce>`
with the nonce exactly as printed, and refuses if the task, runs, model, budget or timeout changed, or
if the plan is more than 30 minutes old. The weekly task never runs it.

The results land in `ablate/<YYYYMMDD-HHMMSS>/` under the reports folder, and the joined report is
`report.md` there. Every report opens with four framing lines:

- One task is a data point, not a verdict.
- Untested is not no difference: the task never exercised those rules.
- Neighbouring code substitutes for rules; each row names whether it rests on new files or edits.
- Cheaper models lean on rules more than the model used here.

User-level settings and user `CLAUDE.md` are a constant: they load in both arms and are not ablated.
The report's Constants section says so. Untested rules are kept apart from followed anyway, and an arm
with no finished run gives no conclusion.

## The `/cta-reports` pane

A pane (a mod in `hooks/register.tsx`) that lists the reports in your local reports folder, shows each
recommendation and lets you accept, defer or reject it with a reason. Below the recommendations it lists
every rot audit item (broken, stale and permission) from the report JSON, each with its ID, location,
problem and fix, and an Accept button (not for connectors) and a Dismiss button that asks for a reason.
A decided item shows its decision and issue link; an item from an older report with no ID shows no
buttons. Decisions are read from `decisions.jsonl` in your reports folder. It uses only the
`claude-code` mod API.

## Where things live

Reports stay on this machine, in `[learn] reports_dir` (default `~/.local/share/cta/learn`):

| Path | Holds |
|---|---|
| `reports/<YYYY-MM-DD>.md`, `.json`, `.html` | The weekly report in three forms |
| `reports/index.json` | The list of reports |
| `reports/<YYYY-MM-DD>.delivery.json` | How the report was delivered |
| `backlog.md` | Recommendations past the cap of five |
| `decisions.jsonl` | The decision log, one line per decision |
| `kb-audit.json`, `kb-audit.md` | The KB audit ledger: current findings and a log of each run |
| `rules-drift.json`, `rules-drift.md` | The rules drift ledger: current claims and a log of each run |
| `kb-fix/<YYYY-MM-DD>` | The worktree `learn:kb-fix` edits, on branch `kb-fix/<YYYY-MM-DD>` |

The decision log is local too. The nightly telemetry backup keeps a copy; on a new machine, restore it
first (see the Restore steps in [telemetry/README.md](../../telemetry/README.md)) so dismissed items stay dismissed.

## Config

Settings live in `~/.config/cta/config.toml` (the `CTA_CONFIG` environment variable points
elsewhere). Every key is optional. A bad value is replaced by its default and reported as a note.
The values below are placeholders.

```toml
kb = "~/notes"

[learn]
kb_dir = "learn"
exclude_organization_ids = ["example-org-id"]
exclude_owners = ["example-owner"]
fallback_repo = "owner/repo"

[learn.delivery]
to = "you@example.com"
```

| Key | Default | Meaning |
|---|---|---|
| `kb` (top level) | unset | Knowledge-base repo. Optional: the report and `learn:decide` run without it. |
| `[learn] kb_dir` | `learn` | Folder under `kb` for learn files. Relative, no `..`. |
| `[learn] reports_dir` | `~/.local/share/cta/learn` | Local folder for reports, `backlog.md` and `decisions.jsonl`. Absolute or starting with `~/`, no `..`. |
| `[learn] exclude_organization_ids` | `[]` | Work organization IDs. Their events are dropped before ranking. Replaces the old `organization_ids` key, which is now ignored with a note. |
| `[learn] exclude_owners` | `[]` | Marketplace repo owners whose skills are left out of the report. |
| `[learn] fallback_repo` | unset | `owner/name` repo where `learn:decide` files an issue when the skill's own repo is not writable. |
| `[learn] prometheus_url` | `http://127.0.0.1:9090` | Prometheus the report reads. |
| `[learn] loki_url` | `http://127.0.0.1:3100` | Loki the report reads. |
| `[learn] grafana_url` | `http://127.0.0.1:3000` | Grafana the report links to. |
| `[learn] otlp_url` | `http://127.0.0.1:4318` | OTLP endpoint that receives the `cta.learn.decision` event. |
| `[learn] min_sessions` | `3` | Fewest sessions a skill needs to become a recommendation candidate. |
| `[learn] followup_reports` | `4` | Reports a follow-up on a decision appears in before it ends. |
| `[learn.kb_audit] files` | `["MEMORY.md", "PREFERENCES.md", "priorities/*.md"]` | KB files `learn:kb-audit` checks, as relative globs. No `..` and no absolute paths; one bad entry keeps the default and adds a note. |
| `[learn.delivery] to` | unset | The one address `learn:deliver` emails. Optional: while it is unset, `deliver` raises a notification instead of sending mail. |
| `[learn.delivery] channel` | `email` | Delivery channel. |
| `[learn.delivery] format` | `html` | Delivery format. |
| `projects` (top level) | `{}` | Repo path to slug table. The learn report scans each listed repo for broken skills and stale rules. |

`exclude_organization_ids` replaces the earlier `organization_ids`. A leftover `organization_ids`
is ignored and adds a note. A skill, event or episode counts unless its organization is in
`exclude_organization_ids` or its marketplace owner is in `exclude_owners`; until the work
organization ID is listed, work skills appear in the report.

## Email

The unattended weekly email goes only to `[learn.delivery] to`. `learn:deliver` takes the address
from the config, sends a single recipient with no cc or bcc, and does not send when the report
text asks for another recipient.

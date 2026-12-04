# monitor

Watches the GitHub repos you list and reports releases that are new since the last check, and builds the CTA digest
(packages, new releases and problems) twice a day, and runs the weekly learn report every Monday. The collectors read data only and never send, notify or schedule
anything; `monitor:digest` and `monitor:weekly-report` send only through `core:deliver`, to the owner address.

## Install

```text
/plugin marketplace add mattjenks/cta-skills
/plugin install monitor@cta
```

## Requirements

- `uv` on your `PATH`; the script runs as `uv run --script`. Standard library only.
- Network access to `api.github.com`. No token and no account.

## Config

The watch list is `[monitor] watch` in `~/.config/cta/config.toml`. Each entry is `owner/repo`.

```toml
[monitor]
watch = ["coleam00/skills", "obra/superpowers", "jkeen/tracking_number_data"]
```

`releases.py watch add OWNER/REPO` appends an entry. It rewrites only that array; for any other shape it stops and
asks you to edit the file by hand. An entry that is not `owner/repo` is refused before any network call.

## Skills

| Skill | What it does |
|---|---|
| `monitor:releases` | Reports new releases for the watch list as collector JSON, and adds repos to the list. |
| `monitor:digest` | Collects mail scan, carrier refresh, package board and releases, then sends one email through `core:deliver`. |
| `monitor:weekly-report` | Runs the KB audit, rules drift and the report, then emails the report through `core:deliver`. |
| `monitor:tidy` | Called by a scheduled task after a delivery: moves older copies of the digest or the weekly report to Gmail's Trash and keeps the newest. Never a permanent delete. |
| `monitor:schedule` | Sets up the two daily digest tasks (06:00 and 12:45) and the weekly report task (`cta-weekly-report`, Monday 07:00) as Claude desktop scheduled tasks. After updating, run `/monitor:schedule` once. |

## State

The ids of releases already seen are kept in `~/.local/share/cta/monitor/releases.json` (override the folder with
`CTA_MONITOR_DIR`). A repo seen for the first time is seeded: its current releases are recorded and not reported.
Drafts and prereleases are skipped. A failed fetch leaves that repo's state alone and sets `ok` to `false`.

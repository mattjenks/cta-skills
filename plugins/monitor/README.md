# monitor

Watches the GitHub repos you list and reports releases that are new since the last check. It reads public release
data only; it never sends, notifies or schedules anything. The CTA digest runs it and delivers the result.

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

## State

The ids of releases already seen are kept in `~/.local/share/cta/monitor/releases.json` (override the folder with
`CTA_MONITOR_DIR`). A repo seen for the first time is seeded: its current releases are recorded and not reported.
Drafts and prereleases are skipped. A failed fetch leaves that repo's state alone and sets `ok` to `false`.

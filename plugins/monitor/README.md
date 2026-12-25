# monitor

Watches the GitHub repos you list and reports releases that are new since the last check, and builds the CTA digest
(packages, new releases, unread research topics and problems) twice a day, reads newsletters and feeds in the morning run only, and runs the weekly learn report every Monday. The collectors read data only and never send, notify or schedule
anything; `monitor:digest` and `monitor:weekly-report` send only through `core:deliver`, to the owner address.

## Install

```text
/plugin marketplace add mattjenks/cta-skills
/plugin install monitor@cta
```

## Requirements

- `uv` on your `PATH`; the script runs as `uv run --script`. Standard library only.
- Network access to `api.github.com` and to each configured feed's host. No token and no account.

## Config

The watch list is `[monitor] watch` in `~/.config/cta/config.toml`. Each entry is `owner/repo`.

```toml
[monitor]
watch = ["coleam00/skills", "obra/superpowers", "jkeen/tracking_number_data"]
```

`releases.py watch add OWNER/REPO` appends an entry. It rewrites only that array; for any other shape it stops and
asks you to edit the file by hand. An entry that is not `owner/repo` is refused before any network call.

Every digest lists the unread articles from the `research` plugin in two sections. "Today's research topics" holds
the articles not yet shown and those first shown today. "Previous research topics" holds the older ones. Each
section groups its articles under a subheader for each source. Articles with no source come last, under "Other".
Each line is the linked title. An article counts as shown only when the digest was emailed. Without the `research`
plugin, the digest shows a Problems line instead.

Newsletters and feeds are optional. The morning digest reads the senders and feeds you list, picks the articles
that fit what you have built and what you need, and files the mail after the digest is delivered. It needs the `research` plugin:
the picks are stored in its database, a stored article is not picked again, and mail is filed only after the
picks are stored. A full article whose link's page name does not name its title links to its email. A teaser keeps its link. Add this to the same file:

```toml
[monitor.newsletters]
senders = ["newsletter@example.com", "editor@example.org"]   # the newsletters to process
label = "cta/newsletters/processed"                          # default

[[monitor.newsletters.feeds]]
name = "Example Labs"                      # the subheader in the digest
url = "https://example.com/feed.xml"       # RSS or Atom, https only
```

`senders` lists the newsletters to process; mail from anyone else is ignored. Articles and repos they link to are
read on whatever site they live. Add one `[[monitor.newsletters.feeds]]` table per feed. You can list senders,
feeds or both. With no `[monitor.newsletters]` section, or neither a `senders` nor a `feeds` key, the step is
skipped with no Problems line. An empty `senders` list with no feeds is an error.

The step takes feed entries from the last 30 days, at most 40 new ones per run. It never opens a feed item in a
browser. A feed that fails adds one Problems line, and the other feeds still load.

## Skills

| Skill | What it does |
|---|---|
| `monitor:releases` | Reports new releases for the watch list as collector JSON, and adds repos to the list. |
| `monitor:digest` | Collects mail scan, carrier refresh, package board and releases, then sends one email through `core:deliver`. It lists unread research topics. With `--newsletters` it first stores new picks and files the newsletters after delivery. |
| `monitor:newsletters` | Scores newsletter and feed articles against your open needs and what you have built, stores the picks with `research:add`, and files the mail. The digest calls it. |
| `monitor:weekly-report` | Runs the KB audit, rules drift and the report, then emails the report through `core:deliver`. |
| `monitor:tidy` | Called by a scheduled task after a delivery: moves older copies of the digest or the weekly report to Gmail's Trash and keeps the newest. Never a permanent delete. |
| `monitor:schedule` | Sets up the two daily digest tasks (06:00 and 12:45) and the weekly report task (`cta-weekly-report`, Monday 07:00) as Claude desktop scheduled tasks. The morning task passes `--newsletters`; the afternoon task does not. After updating, run `/monitor:schedule` once so the morning task picks up the flag. |

## State

The ids of releases already seen are kept in `~/.local/share/cta/monitor/releases.json` (override the folder with
`CTA_MONITOR_DIR`). A repo seen for the first time is seeded: its current releases are recorded and not reported.
Drafts and prereleases are skipped. A failed fetch leaves that repo's state alone and sets `ok` to `false`.

The feed items already handled are kept for 90 days in `newsletters/seen.json` in the same folder.

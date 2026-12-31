# monitor

Watches the GitHub repos you list and reports releases that are new since the last check, and builds the CTA digest
(packages, print orders, new releases, unread research topics and problems) twice a day, reads newsletters, feeds and X posts in the morning run only, and runs the weekly learn report every Monday. The collectors read data only and never send, notify or schedule
anything; `monitor:digest` and `monitor:weekly-report` send only through `core:deliver`, to the owner address.

## Install

```text
/plugin marketplace add mattjenks/cta-skills
/plugin install monitor@cta
```

## Requirements

- `uv` on your `PATH`; the script runs as `uv run --script`. Standard library only.
- Network access to `api.github.com` and to each configured feed's host. These need no token and no account.
- For X posts only: macOS, network access to `api.x.com`, and an X bearer token in the Keychain.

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

With the `orders` plugin, every digest also has a "Print orders" section after the packages. It lists overdue
orders, orders due in the next seven days and the next ones due, then how many are open, undated or waiting on
someone else. It holds names, items, dates and statuses. If the orders step fails or the plugin is missing, the
digest shows a Problems line instead.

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
feeds, people (below) or any mix. With no `[monitor.newsletters]` section, or no `senders` key and no feeds or
people, the step is skipped with no Problems line. An empty `senders` list with no feeds and no people is an
error.

The step takes feed entries from the last 30 days, at most 10 new ones per feed in a run. Older ones come in on
later runs. It never opens a feed item in a browser. A feed that fails adds one Problems line, and the other
feeds still load.

## X posts

The morning run can also score posts by people you follow on X. Each post passes the same value check as an
article. A kept post appears in the digest under the person's name, with a one-line title written by the
scoring agent. Add one table per person:

```toml
[monitor.newsletters]
posts_per_day = 60          # daily cap, 10 to 100; 60 is the default

[[monitor.newsletters.people]]
name = "Ada Example"        # the subheader in the digest
handle = "ada_example"      # the X handle
```

A handle holds 1 to 15 letters, digits or underscores. The handles must fit in one search of 512 characters. A
person with the same `name` as a feed shares its subheader.

The step reads posts, and leaves out reposts and replies. It also reads a post's thread: what its author wrote
under it, one reply under the next. No one else's reply is read. The author's answer to another person is left
out, and so is what follows that answer. Up to 25 replies join the first post, as one item with one link. A
post's text, thread included, is cut at 12,000 characters.

The first run reads the last 7 days, up to the cap. Later runs read newer posts. A person you add later starts from there too, not from the last 7 days. When more
posts wait than the cap allows, the oldest are skipped. A failure on X adds a Problems line, and mail and feeds
carry on. If a person changes handle, change it in the config: the old handle finds no new posts.

Threads come from one more search, made when there is a new post. It reads page after page while at least 30
posts are left in the day's cap. That search also has a limit of 512 characters. People are added in the order
you list them while they fit. A Problems line says when some do not fit, when the day's cap is too low to read
threads, or when a thread may be cut short. The first posts are kept and scored in each case.

### Token

Make an app in X's developer console and copy its bearer token. The app must be on X's pay-per-use plan, else X
answers 403. Then run this command yourself. It prompts for the value, so the token never appears in the
command:

```sh
security add-generic-password -s cta-x -a bearer -T /usr/bin/security -U -w
```

`-T /usr/bin/security` lets the `security` tool read the item with no dialog. If the Keychain is locked, the read
gives up after 10 seconds and the digest lists it under Problems. `-T` also lets any program you run read the
item through that tool. The script sends the token only to `https://api.x.com`.

### Cost

X's prices on 2026-12-25: $0.005 per post read. The account ids are looked up once and kept, at about $0.01
per person. A handle X does not find is looked up again on every run. At 60 posts a day, a 31-day month costs at most about $9.30.
Thread replies count toward the same cap, so threads do not raise that limit. A reply can bring two more posts:
the one it answers and one it quotes. So each page of the thread search asks for a third of what is left of the
day, and needs at least 30 left. Set a spending limit in X's console.

### What is kept

- The research database keeps each kept post's link, the person's name, the need, the one-line title and two
  bullets. The scoring agents write the title and bullets, and are told never to quote the post.
- The run folder holds post text until the picks are stored, then the step removes it. When a run stops early,
  the next run removes it. That covers run folders under `runs/` in the `monitor` folder.
- `newsletters/posts.json` keeps the newest post read, the day's count and the account ids.
  `newsletters/seen.json` keeps the links of handled posts for 90 days.
- Claude Code's own session transcripts hold the post text that the scoring agents read. Claude Code removes
  them on its own schedule.

## Principles

You can name a folder of principles files. Each is one Markdown file for one subject. The newsletter step
scores articles against their topics. Add this to the config file:

```toml
[principles]
dir = "~/notes/principles"
```

`/core:init-principles` can suggest starter files and write the ones you keep.

The file name uses lowercase letters, digits and hyphens, at most 40 characters. `README.md` is skipped.
Topics are the rows of the first table under `## Topics`: a weight, then the topic. Write your rules below the
table. An example, `gardening.md`:

```markdown
# Gardening

## Topics

| Weight | Topic |
|---|---|
| top | Testing soil before adding feed |
| high | Watering on a schedule |
| medium | Choosing seeds for shade |

## Rules

- GARDEN-1: Test the soil once each spring.
```

The weight is `top`, `high` or `medium`. The scoring agent says how useful an article is to a topic. The use
and the weight together give the score. An article passes at 7.

| Use | The article | `top` | `high` | `medium` |
|---|---|---|---|---|
| `apply` | teaches a method, setting, tool or practice to try | 10 | 8 | 7 |
| `inform` | gives a finding, lesson, comparison or argument | 8 | 6 | 5 |
| `mention` | only names the topic, such as a launch notice or sales pitch | 3 | 2 | 1 |

An article that passes on a topic is kept only when it adds something new or better to what you already do. At
most 10 items of each feed or person go on to that check in a run, and at most 50 in all, shared evenly between
the sources. The rest wait for a later run. Newsletter articles always go on, and count toward the 50.
A missing folder or a bad row adds a Problems line. Only you change these files,
by hand or by approving the exact text in `/core:update-principles`.

A kept topic article can also suggest one rule: a new one, or a change to one of the rules in that file. The
text is checked, and a rule you already have or have seen suggested is dropped. The digest shows it under the
article as `Suggested rule for <file>: <text>` or `Suggested change to <file> <ID>: <text>`. A suggestion
changes no file.

## Skills

| Skill | What it does |
|---|---|
| `monitor:releases` | Reports new releases for the watch list as collector JSON, and adds repos to the list. |
| `monitor:digest` | Collects mail scan, carrier refresh, package board and releases, then sends one email through `core:deliver`. It lists print orders and unread research topics. With `--newsletters` it first stores new picks and files the newsletters after delivery. |
| `monitor:newsletters` | Scores newsletter articles, feed articles and X posts against your open needs and what you have built, stores the picks with `research:add`, and files the mail. The digest calls it. |
| `monitor:weekly-report` | Runs the KB audit, rules drift and the report, then emails the report through `core:deliver`. |
| `monitor:tidy` | Called by a scheduled task after a delivery: moves older copies of the digest or the weekly report to Gmail's Trash and keeps the newest. Never a permanent delete. |
| `monitor:schedule` | Sets up the two daily digest tasks (06:00 and 12:45) and the weekly report task (`cta-weekly-report`, Monday 07:00) as Claude desktop scheduled tasks. The morning task passes `--newsletters`; the afternoon task does not. After updating, run `/monitor:schedule` once so the morning task picks up the flag. |

## State

The ids of releases already seen are kept in `~/.local/share/cta/monitor/releases.json` (override the folder with
`CTA_MONITOR_DIR`). A repo seen for the first time is seeded: its current releases are recorded and not reported.
Drafts and prereleases are skipped. A failed fetch leaves that repo's state alone and sets `ok` to `false`.

The feed items already handled are kept for 90 days in `newsletters/seen.json` in the same folder.

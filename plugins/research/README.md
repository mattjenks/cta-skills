# research

Keeps the articles worth reading in a local database, so a picked article stays listed until you mark it read.

## Install

```text
/plugin marketplace add mattjenks/cta-skills
/plugin install research@cta
```

## Skills

| Skill | What it does | Say |
|---|---|---|
| `/research:search` | Lists and finds saved articles and suggested rules. It changes nothing. | "what's unread" |
| `/research:update` | Marks read or unread, deletes, restores, edits and declines a suggested rule. | "I read the agent memory one" |
| `/research:add` | Stores the articles file a source step wrote. | called by a source step |

An article matches your words when the title is the same, or 80% of its words are. The skill then acts without
asking. It also acts when your words fit one article. It asks when they fit different articles.
You can say filler words such as "the", "one" and "article" around a title. `match` handles them.

## Requirements

- `uv` on your `PATH`; the script runs as `uv run --script`. Standard library only.

## Database

`~/.local/share/cta/research/research.db`, in a folder only you can read (mode 700). Set another folder with
`CTA_RESEARCH_DIR`, or in `~/.config/cta/config.toml` (absolute, `~` expanded, no `..`):

```toml
[research]
dir = "~/notes/research"
```

The nightly telemetry backup zips the database to `research/research-<day>.zip` and keeps 7 days of copies.

## Script

```text
research.py add --file PATH [--out PATH]
research.py known --out PATH
research.py list [--status unread|read|all] [--text T] [--need T] [--project P] [--source S]
                 [--since YYYY-MM-DD] [--until YYYY-MM-DD]
research.py show ID
research.py match TEXT [--deleted]
research.py mark read|unread ID...
research.py delete ID...
research.py edit ID --field title|url|need_text|project|reason|score|source|mail_from|mail_subject
                 --value-file PATH
research.py rules [--status open|accepted|declined|all] [--out PATH]
research.py rule ID --out PATH
research.py decide accepted|declined|open ID
research.py digest --out PATH [--now ISO]
research.py shown --file PATH [--now ISO]
```

- `add` stores every article in a `cta.research.articles` file, all or none. It never changes a stored row.
- `known` writes the keys of every stored article, whatever its status, so a source step can skip them.
- `list`, `show` and `match` find articles. `mark`, `delete` and `edit` change them.
- `rules` lists suggested rules, `rule` writes one to a file and `decide` sets its status.
- `digest` writes the unread articles to a file. `shown` records the first day each one was delivered.

An article's status is `unread`, `read` or `deleted`. It can also carry one suggested rule, which is `open`,
`accepted` or `declined`. This plugin never changes a principles file: `/core:update-principles` does that. Exit codes: 0 done, 1 database failure, 2 bad input.

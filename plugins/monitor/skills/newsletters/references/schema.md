# Newsletter reply schemas

Every reply and the collector envelope is one JSON object with `"version": 1`. The controller writes each reply
to a file with the Write tool. `newsletters.py merge` reads each file with a 1 MB cap. A reply that is not valid
JSON, or has the wrong `schema` or `version`, becomes one line in the envelope `errors`.

## Needs: `needs.json`

`index` writes it. `needs` lists the open needs. A topic need has `kind` `topic`, a `weight` (`top`, `high` or
`medium`) and the `id` `topic:<file name>:<row number>`. `needs.json` holds `errors` too: one line for each
problem with the `[principles]` folder, such as `principles: the folder was not found`. A bad setting or file
never stops `index`.

## Triage: `cta.monitor.newsletters.triage`

One reply per `batch-<n>.json`. `needs` lists every need the article serves, each with its own `score` (0 to
10) and `need_id` (an `id` from `needs.json`). A topic entry holds a `use` in place of a `score`: `apply`,
`inform` or `mention`. An article that serves no need has an empty `needs`.

```json
{"schema": "cta.monitor.newsletters.triage", "version": 1,
 "scores": [{"id": "a1b2c3d4e5f6",
             "needs": [{"need_id": "alpha:backlog:1", "score": 8},
                       {"need_id": "topic:gardening:2", "use": "inform"}],
             "reason": "Shows how to cache parsed widgets."}]}
```

`shortlist` turns a `use` into a score by the topic's `weight`:

| `use` | `top` | `high` | `medium` |
|---|---|---|---|
| `apply` | 10 | 8 | 7 |
| `inform` | 8 | 6 | 5 |
| `mention` | 3 | 2 | 1 |

`shortlist` takes each article's best need: the highest score, then planned work, a topic and an open question in
that order, then the lower `priority`. A row with a top-level `score` and `need_id` is read as one need.
`shortlist` keeps an item when that best `score` is 7 or more and its `need_id` is in `needs.json`. It drops items
whose key is in the `--known` file and groups the rest by need: needs by `priority`, then by their best score, and
articles by score within a need. `score` must be a number from 0 to 10; `id` and `need_id` must be text. A topic
entry needs a known `use`. A need that breaks these rules is skipped.

At most 10 passing items of each feed or person go on to the read and fit steps, best first, and at most
50 in all. The places are shared evenly: every source's best item, then every second best. The rest are listed by
`id` in `waiting`. Every `newsletter` item goes on, because its mail is filed today, and counts toward the 50.
`seen` leaves a waiting item for a later run; the third day marks it done.

`--known PATH` is the file `/research:search known` wrote: `{"schema": "cta.research.known", "version": 1,
"ok": true, "keys": [...]}`. A key is the canonical link; for a Gmail link it also holds the title. A missing or
wrong file exits 2.

`shortlist` writes `DIR/newsletters/shortlist.json` as `{"shortlist": [...], "waiting": [...], "errors": [...]}`.
Each entry holds `id`, `url`, `title`, `source`, `source_type`, `need`, the best `score` and the triage `reason`.
Each `errors` line names a triage file by its name stem and the problem kind, such as
`triage reply triage-2: reply is not JSON`. Stdout holds only `{"shortlist": [...]}`. `merge` puts these lines
first in the envelope `errors`, then the `errors` of `needs.json`.

## Read: `cta.monitor.newsletters.read`

One reply per shortlisted item. `repo_url` is `null` unless the page links `https://github.com/<owner>/<repo>`.
`merge` keeps `repo_url` only in that exact form. For an
article linked to its email, `shortlist` writes this file itself, with the repo link the email gave. It also
writes the file for a `post`, with the post's text as `technique`, so no X link is fetched. Its `repo_url` is
`null`.

```json
{"schema": "cta.monitor.newsletters.read", "version": 1, "id": "a1b2c3d4e5f6",
 "technique": "Cache parsed widgets by content hash.",
 "prerequisites": "A stable hash of the widget source.",
 "repo_url": "https://github.com/example/widget-cache"}
```

## Article list (fetch agent)

One file per message, `DIR/newsletters/mail/<message_id>.items.json`. `extract --items` decodes a kit tracking
link, keeps any plain https link on any host, drops a title with a sponsor cue, caps `summary` at
1500 characters and treats any `kind` other than `full` as `teaser`.

A `full` article with a summary gets the Gmail link to its email when it has no link, or when the last part of
its link's path holds less than half of the title's words. A dropped `https://github.com/<owner>/<repo>` link is
kept as `repo_url`. A `teaser` keeps its link.

```json
{"items": [{"title": "KV cache explained", "url": "https://fff.click.kit-mail3.com/...", "summary": "...",
            "kind": "full"}]}
```

## Teaser read: `cta.monitor.newsletters.read` with `reads`

One reply per `teaser-<n>.json`. Each item in that file holds `id`, `url`, `title` and `source_type`: `newsletter`
or `feed`. A `feed` item is never opened in a browser; a failed feed page gets an empty `technique`. `enrich` takes
each entry with a `technique` for a `teaser` candidate: the `technique` becomes its blurb, its `kind` becomes
`full`, a plain https `final_url` replaces its URL, and it writes `read-<id>.json` in the single read shape below.
A teaser whose fetch failed stays a teaser and is still triaged on its title.

## Fit: `cta.monitor.newsletters.fit`

One reply per read reply. `effort` is `small`, `medium` or `large`. `bullets` holds exactly two strings, cut to 300
characters. A topic need also has `adds`: `new`, `better` or `same`, and may have `rule`:
`{"action": "add"|"change", "file": "<stem>", "id": "<ID>"|null, "text": "..."}`. Each `evidence` entry is a path that exists
under an allowed root and not under `gigatech-kb`.

```json
{"schema": "cta.monitor.newsletters.fit", "version": 1, "id": "a1b2c3d4e5f6",
 "keep": true, "already_built": false,
 "evidence": ["/home/me/kb/projects/alpha/README.md"],
 "first_step": "Add a hash key to the parser in plugins/alpha/scripts/parse.py.",
 "effort": "small",
 "bullets": ["Serves the widget-parsing backlog item in projects/alpha/README.md.",
             "plugins/alpha/scripts/parse.py has no cache today."]}
```

`merge` drops an item when `keep` is false, `already_built` is true, the need is no longer in `needs.json`,
`evidence` is empty, or any evidence path is missing, outside the allowed roots, or under `gigatech-kb`. It also
drops a topic item unless `adds` is `new` or `better`. `title`, `url`, `source`, `source_type` and the need come
from `shortlist.json` by `id`. A reply cannot change them. Only `bullets` and `repo_url` come from replies. A reply
whose `id` is not in the shortlist is dropped.

## Collector envelope: `cta.monitor.newsletters`

Written by `merge --out PATH`. The keys are exactly `schema`, `version`, `ok`, `errors` and `items`. The
envelope holds no counts. `errors` also holds the lines from `feeds.json` and `posts.json`. A post's `title` is
the triage `reason`, or `Post by <name>` when the reason is empty.

```json
{"schema": "cta.monitor.newsletters", "version": 1, "ok": true, "errors": [],
 "items": [{"title": "Cache parsed widgets", "project": "alpha",
            "need": {"text": "Speed up widget parsing", "path": "/home/me/kb/projects/alpha/README.md"},
            "bullets": ["Serves the widget-parsing backlog item.", "The parser has no cache today."],
            "url": "https://example.com/cache-widgets",
            "repo_url": "https://github.com/example/widget-cache",
            "source": "Towards Data Science"}]}
```

## Articles file: `cta.research.articles`

Written by `merge --articles PATH`, with an empty list when nothing was kept. `merge` first removes any old
`DIR/newsletters/added.json`. `/research:add` stores this file. An article whose link is not printable is left
out, with one line in the envelope `errors`.

`source_type` is `feed` for a feed item, `post` for an X post, else `newsletter`. For a feed item, `source` is
the feed's `name`. For a post, `source` is the person's `name`.

An article linked to its email also has `mail_from` (the sender's bare address) and `mail_subject`, from the
thread's first message in `messages.jsonl`. It has both keys or neither. Other articles have neither.

An article has `rule` only when its fit reply's suggestion passed every check, as
`{"action": "add", "file": "gardening", "id": null, "text": "Water the seed trays from below."}`. `merge` keeps
it when the need is a topic need, `file` names that need's own principles file, the file is directly in the
`[principles]` folder and at most 64 KiB of UTF-8, the text passes the rule check, `id` is null for `add` and
names exactly one rule for `change`, and no known rule, rule of that file or earlier suggestion of the run has
the same words. `merge` prints `{"out", "rules_dropped"}`: the count of suggestions on kept articles that it
dropped.

`merge --rules PATH` reads the file `/research:search rules` wrote: `{"schema": "cta.research.rules",
"version": 1, "ok": true, "rules": [{"action", "file", "rule_id", "text", "status"}]}`. A bad file drops every
suggestion and adds the error `rules: the known rules could not be read`. Without `--rules`, every suggestion is
dropped with no error.

```json
{"schema": "cta.research.articles", "version": 1,
 "articles": [{"title": "Cache parsed widgets", "url": "https://example.com/cache-widgets",
               "repo_url": null, "source_type": "newsletter", "source": "Towards Data Science", "score": 8,
               "need_id": "alpha:backlog:1", "need_text": "Speed up widget parsing", "project": "alpha",
               "reason": "Shows how to cache parsed widgets.",
               "suggestions": ["Serves the widget-parsing backlog item.", "The parser has no cache today."]}]}
```

## Feed records

`feeds --run DIR --known PATH` replaces the feed rows of `DIR/newsletters/items.jsonl` with the new entries of
the last 30 days, at most 10 a feed, newest first. Each row has `kind` `teaser`, `source_type` `feed` and an empty
`blurb`. It leaves out entries in the `--known` file or done in `seen.json`. It prints `{"feeds", "items"}`.

It writes `DIR/newsletters/feeds.json`, one line per problem:

```json
{"errors": ["Example Labs: feed could not be read"]}
```

`seen.json` is in `~/.local/share/cta/monitor/newsletters/` (`CTA_MONITOR_DIR` overrides the `monitor` folder).
Each key is an article key, as in the `--known` file. When it cannot be read, `feeds` reads no feed and says so
in `feeds.json`.

```json
{"version": 1, "items": {"https://example.com/cache-widgets":
  {"date": "2030-01-15", "tries": 1, "done": true}}}
```

`seen --run DIR --triage FILE... --fit FILE...` runs after the articles are stored, and exits 2 before that. A feed
item or post is done when it was scored, not shortlisted and not in `waiting`, or when it was shortlisted, read and
got a fit reply. An item whose page or scoring failed is left for another try. Each day adds at most one try; the
third marks it done. Keys older than 90 days are dropped. It then moves the saved place for posts and removes the
run's post text. It prints `{"done", "retry"}`.

## Post records

`posts --run DIR --known PATH` replaces the post rows of `DIR/newsletters/items.jsonl`. Each row has `kind`
`full`, `source_type` `post`, the `title` `Post by <name>`, the post's text as `blurb` (up to 12000
characters), the person's name as `source`, and `post_id`. It prints `{"people", "read", "items"}`, never
post text. `read` counts the posts X returned, threads included. When the folder's old post text cannot be removed, it reads nothing and leaves the rows as they are.

The `blurb` can hold a thread: the first post's text, then up to 25 replies its author wrote under it, in the
order posted. When the search for new posts gives a row, one more search asks for the replies those authors
wrote to themselves. A reply joins when its author and conversation match the first post, and the post it
answers is already in the thread. A reply with two `replied_to` references does not join. There is one row and
one link for a thread.

The thread search follows X's `next_token` page by page. Each page asks for a third of what is left of the day's
cap, at most 100, and needs at least 30 left. The pages also end on a page with nothing new, a repeated token or
a token of the wrong shape. A post whose text cannot be decoded is left out.

It writes `DIR/newsletters/posts.json`. `errors` holds one line per problem. `newest` is the newest post id
read, or `null`. `clean` is `false` while the run folder may hold post text.

```json
{"errors": ["X: account not found: Ada Example"], "newest": "1900000000000000000", "clean": false}
```

`seen` empties each post's `blurb`, deletes its `read-<id>.json` and sets `clean` to `true`. The next `posts`
does the same for each run folder under `runs/` in the `monitor` folder that still has `clean` `false`.

A second `posts.json`, beside `seen.json`, keeps the state between runs. `newest` is the saved place, `day` and
`read` count the posts read per UTC day (for threads, each different post X returned, parents included), and `ids` maps each lowercase handle to its account id.

```json
{"version": 1, "newest": "1900000000000000000", "day": "2030-01-15", "read": 12,
 "ids": {"ada_example": "1000000001"}}
```

## Filing records

- `actions --run DIR` prints `{"label", "message_ids"}`: each id in `messages.jsonl` not yet filed. It exits 2
  with `articles are not stored yet` when `DIR/newsletters/articles.json` is missing or unreadable, or when it
  holds articles and `added.json` does not say `ok`.
- `done --run DIR --message-id ID --result filed|gone|failed` appends to `DIR/newsletters/filed.jsonl`. An id
  that does not match the message id pattern, or is not in `messages.jsonl`, exits 2. A `failed` record does not
  hide the id from `actions`.

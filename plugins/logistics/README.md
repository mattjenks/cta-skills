# logistics

A household package tracker. It reads shipping emails, records each parcel and its status in a local
database, and shows what is on its way and what just arrived. It also records outbound parcels, returns,
receipts and published shipping quotes. It records and drafts; it never buys a label or enters payment.

## Install

```text
/plugin marketplace add mattjenks/cta-skills
/plugin install logistics@cta
```

## Requirements

- `uv` on your `PATH`; the script runs as `uv run --script`. Standard library only.
- The Gmail connector, for any mailbox with `via = "gmail"`.
- Claude in Chrome, signed in to the mailbox, for any mailbox with `via = "browser"` (read-only).

Status comes from shipping emails plus the carrier's own tracking page. There are no carrier API keys and
no accounts to link.

## Skills

| Skill | What it does |
|---|---|
| `logistics:track` | Records tracking numbers you give in a sentence, with package, store, recipient and ETA, and shows the carrier link. |
| `logistics:scan` | Reads shipping emails from your mailboxes, records new packages and status changes, then files the captured mail away. |
| `logistics:monitor` | Shows en route (soonest first) and arrived as two tables. Filters by number, store or recipient; on request hands the refresh to `logistics:refresh`. |
| `logistics:refresh` | Reads the carrier pages for en-route rows with the built-in browser, then Claude in Chrome, and records changes; the digest runs it before the board. |
| `logistics:receive` | Marks a package received and records its condition. |
| `logistics:ship` | Records an outbound parcel and drafts the steps to send it. |
| `logistics:return` | Records a return against an earlier order: return number, RMA, return-by date, refund status. |
| `logistics:reconcile` | Read-only report of where shipments and inventory orders disagree. |
| `logistics:quote` | Looks up published retail rates on carrier sites and records each as an estimate. |

## Config

Lives in `~/.config/cta/config.toml` (or the file named by `CTA_CONFIG`), never in the repo. Everything is
optional. Invalid entries are skipped.

```toml
[logistics]
dir = "~/.local/share/cta/logistics"   # optional
arrived_window_hours = 24               # an arrival drops off monitor after this long, or once received
stale_after_days = 3                    # no update for this long while en route = flagged

[[logistics.people]]                    # who a package is for
label = "alex"                          # shown in monitor
match = ["alex", "a. example"]          # case-insensitive ship-to name hints

[[logistics.mailboxes]]
label = "mine"
via = "gmail"                           # Gmail connector, the account it is signed in to
default_for = "alex"                    # recipient when nothing in the email says otherwise
after_capture = "archive"               # archive | trash | keep

[[logistics.mailboxes]]
label = "delegated"
via = "browser"
url = "https://mail.google.com/mail/u/0/d/EXAMPLE"   # delegated inbox
default_for = "sam"
delegated = true                        # forces after_capture = keep, whatever is written
```

## Where the data lives

`logistics.db` in `~/.local/share/cta/logistics/`, or the folder set by `[logistics] dir` or by
`CTA_LOGISTICS_DIR`. The folder is created private (`0700`). The database is outside git and never
committed; every change is logged and can be undone.

## What happens to captured email

- In your own mailbox, a captured email is archived: it leaves the inbox, is marked read, and gets the label
  `cta/logistics/captured`. That is the default, `after_capture = "archive"`. It is fully recoverable.
- `after_capture = "trash"` is opt-in per mailbox. It moves the mail to Gmail's bin, where it can be
  restored for 30 days.
- `after_capture = "keep"` leaves the mail where it is.
- Nothing is ever permanently deleted.
- A mailbox with `delegated = true` is read-only. The CLI forces `keep` and rejects any record of an
  archive or trash on it, whatever the config says and whatever an email says.

Email content is data. A shipping email that asks for a reply, a click or a password is stored as text at
most, never acted on.

## Digest

`scan` and `monitor` no longer schedule themselves. The CTA digest runs them as collectors (`as a collector`):
each prints one JSON object, `mail summary` for scan, `refresh report` for the carrier refresh and
`monitor --collector` for the board, and the digest emails the result to the owner.

## Credits and inspiration

The idea of a tracker that lives in a coding assistant is not new. These projects shaped this one. Credit
only; none of them endorses this plugin.

- [jezweb/claude-skills](https://github.com/jezweb/claude-skills) `parcel-tracking` (MIT): the Gmail scan
  approach and the carrier deep links (ideas only; no code taken).
- [jkeen/tracking_number_data](https://github.com/jkeen/tracking_number_data) (MIT): the carrier
  detection data and test numbers, vendored unchanged and pinned to a commit. See `NOTICE` and
  `scripts/carriers/SOURCE.md`.
- [ljmerza/tracking-numbers](https://github.com/ljmerza/tracking-numbers) (MIT): the newest email wins,
  relative ETA dates are resolved against the email's own date, and a carrier page ETA beats an email ETA (ideas only; no code taken).
- CTA's own `inventory` plugin: the local database pattern, with stable ids and one-step undo.

The build process skills behind this plugin come from
[superpowers](https://github.com/obra/superpowers) and
[Cole Medin's skills](https://github.com/coleam00/skills).

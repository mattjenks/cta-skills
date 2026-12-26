# CTA — Chief Technology Assistant

CTA is a prescriptive, Claude Code-specific system of skills and hooks for one loop:
**plan → build → deploy → monitor → learn**.

It is opinionated by design: one way through the loop, enforced by hooks rather than suggested.
The assistant's voice is a swappable persona. The bundled one is `default` ("CTA").

## Install

```text
/plugin marketplace add mattjenks/cta-skills
/plugin install core@cta
```

Skills are invoked as `/core:<skill>`.

| Plugin | Install | Skills |
|---|---|---|
| `core` | `/plugin install core@cta` | `/core:<skill>` |
| `build` | `/plugin install build@cta` | `/build:<skill>` (scaffold; skills land in later releases) |
| `learn` | `/plugin install learn@cta` | `/learn:report`, `/learn:decide`, and the `/cta-reports` pane |
| `plan` | `/plugin install plan@cta` | `/plan:brainstorm`, `/plan:prd` |
| `inventory` | `/plugin install inventory@cta` | `/inventory:add`, `/inventory:check`, `/inventory:log`, `/inventory:receive`, `/inventory:update` |
| `fabrication` | `/plugin install fabrication@cta` | `/fabrication:start`, `capture`, `pack`, `recall`, `ideas`, `closeout`, `concept`, `prep`, `remix`, `slice-review`, `troubleshoot`, `calibrate`, `fit`, `refine`, `validate`. Config and Photos permission in [`plugins/fabrication/README.md`](plugins/fabrication/README.md) |
| `logistics` | `/plugin install logistics@cta` | `/logistics:track`, `/logistics:scan`, `/logistics:monitor`, `/logistics:refresh`, `/logistics:receive`, `/logistics:ship`, `/logistics:return`, `/logistics:reconcile`, `/logistics:quote` |
| `monitor` | `/plugin install monitor@cta` | `/monitor:releases`, `/monitor:digest`, `/monitor:newsletters`, `/monitor:weekly-report`, `/monitor:schedule` |
| `research` | `/plugin install research@cta` | `/research:search`, `/research:update`, `/research:add` |

## Learn

The `learn` plugin turns the telemetry into a weekly report on how your skills performed. It drafts
the report, writes a recommendation for each finding, emails it to you and records your decision on
each recommendation. Setup, requirements and the full config are in
[`plugins/learn/README.md`](plugins/learn/README.md).

- `/learn:report` writes the weekly report and opens a knowledge-base PR.
- `/learn:decide` records accept, defer or reject for a recommendation; accept files a GitHub issue.
- `/monitor:weekly-report` runs the report every Monday and emails it through `core:deliver`; `/monitor:schedule` sets up that task.
- `/cta-reports` is a pane that lists reports and lets you decide recommendations from it.

## Logistics

The `logistics` plugin tracks the household's packages. It reads shipping emails, records each parcel in a
local database and shows what is en route and what just arrived. Captured email is archived and labelled,
never deleted, and a delegated mailbox is read-only. Setup and config are in
[`plugins/logistics/README.md`](plugins/logistics/README.md).

## Monitor

The `monitor` plugin builds the CTA Digest: one email to the owner address, twice a day (about 06:00 and 12:45), with
your packages, new releases from the upstream repos you watch, your unread research topics, and any problems
the collectors hit. Collectors only read; `core:deliver` sends, and only to the owner address. Setup and config are in
[`plugins/monitor/README.md`](plugins/monitor/README.md).

The digest goes to `[owner] email`, or `[learn.delivery] to` when that is unset. The watch list is `[monitor] watch`.

```toml
[owner]
email = "you@example.com"             # where the digest goes; falls back to [learn.delivery] to

[monitor]
watch = ["coleam00/skills", "obra/superpowers", "jkeen/tracking_number_data"]

[principles]
dir = "~/notes/principles"               # optional: your principles files

[monitor.newsletters]
senders = ["newsletter@example.com", "editor@example.org"]   # the newsletters to process
label = "cta/newsletters/processed"                          # default

[[monitor.newsletters.feeds]]
name = "Example Labs"                      # the subheader in the digest
url = "https://example.com/feed.xml"       # RSS or Atom, https only
```

Run `/core:init-principles` to get starter principles files and set `[principles] dir`.
Run `/core:update-principles` to add or change one rule. It writes only after you approve the exact text.

Every digest lists unread articles under "Today's research topics" and "Previous research topics". Each section has a subheader for each source. The morning digest also reads `[monitor.newsletters]`: it picks articles from your senders and feeds that fit what you have built and need, stores them with the `research` plugin, then files the mail after delivery. It also scores X posts by the `people` you list; see the [monitor README](plugins/monitor/README.md#x-posts). With no `[monitor.newsletters]` section, or no `senders` key and no feeds or people, that step is skipped.

- `/monitor:schedule` sets up the three desktop scheduled tasks (`cta-digest-am`, `cta-digest-pm`, `cta-weekly-report`); safe to run again. After updating, run it once: the weekly report moved from `learn`, and the morning digest now passes `--newsletters`.
- `/monitor:digest` builds and delivers one digest now.
- `/monitor:weekly-report` builds the weekly learn report and emails it now.
- `/monitor:releases` reports new releases for the watch list and adds repos to it.

## Commit gate

The `build` plugin's commit gate runs as git hooks. Each gated repository points at fixed launchers in
`~/.config/cta/hooks/git/`. The launchers run the plugin folder named in `plugin-root` there.

A plugin update reaches every gated repository once a session loads it. Every gate message names the plugin
version that printed it.

To see a repository's gate without changing it, ask Claude for the gate status, or run this from the plugin
folder:

```sh
uv run --script scripts/kbwork.py gate --status --repo /path/to/repo
```

## Waivers

The `build` plugin's commit gate blocks every Semgrep finding. A finding that is a decision can be waived in
`.cta/waivers.toml`, at the repo root:

```toml
[[waiver]]
rule = "example.iac.storage-default-key.storage-default-key"
paths = ["stacks/**/reports/*.tf"]
reason = "Provider-managed keys are the decision for report storage; see the design's accepted gaps."
```

- `rule` is the exact full name. `paths` may use `*` and `**`, after a literal first folder.
- The assistant proposes the entry, and you approve the edit. Commit it with the code.
- Secrets, dependency findings and skipped files always block.
- An invalid file waives nothing. The PR lists new waivers.

## Requirements

- **macOS.** Desktop notifications (`osascript`), the scheduled jobs (launchd) and the telemetry
  stack (Docker via Colima or Docker Desktop) are macOS-only. Off macOS the hooks still run, but
  notifications are skipped.
- **[uv](https://docs.astral.sh/uv/) on your `PATH`.** Every hook runs as `uv run --script`.
  Without uv the hooks fail to start, and **the secrets guard is OFF**: nothing blocks reads of
  secret files or environment dumps.
- **Claude Code** with plugin marketplaces (`/plugin`) and the `SessionStart`, `PreToolUse`,
  `UserPromptSubmit`, `Stop` and `Notification` hook events. The telemetry stack needs Claude
  Code's OpenTelemetry export; its enhanced (skill-level) telemetry is a beta flag and may change
  between releases.

## Configuration

Personal settings live outside this repository, in `~/.config/cta/config.toml` (the
`CTA_CONFIG` environment variable points elsewhere). Paths are used as given, with `~` expanded;
they are not resolved against `kb` or any other folder.

```toml
persona = "~/notes/personas/me.md"    # persona file; omit for the bundled default ("CTA")
context = ["~/notes/BOUNDARIES.md"]   # files injected at session start, in order
kb = "~/notes"                        # knowledge base; the learn plugin keeps reports here

[notify]
min_turn_seconds = 300                # notify only for turns at least this long; 0 = every turn

[telemetry]
backup_dir = "~/Backups/cta-telemetry" # where the nightly telemetry backup copies the archive

[learn]                               # optional; every key has a default
kb_dir = "learn"
exclude_organization_ids = ["example-org-id"]   # work orgs to leave out
exclude_owners = ["example-owner"]
fallback_repo = "owner/repo"

[learn.delivery]
to = "you@example.com"
```

| Key | Default | Meaning |
|---|---|---|
| `persona` | bundled `default` | Persona file injected at session start. If it is missing, CTA prints `[cta] missing: <path>` and uses the bundled default. |
| `context` | `[]` | Files injected after the persona, in order. A missing one is reported as `[cta] missing: <path>`. |
| `kb` | unset | Your knowledge-base repo. The `learn` plugin writes reports and decisions under it. |
| `[notify] min_turn_seconds` | `300` | Minimum turn length before a desktop notification; `0` notifies on every turn. |
| `[telemetry] backup_dir` | unset | Destination of the nightly telemetry backup; the backup exits 1 while it is unset. |
| `[learn] kb_dir` | `learn` | Folder under `kb` for learn files. Reports, `verdicts.jsonl` and `overflow.md` live locally in `[learn] reports_dir` (default `~/.local/share/cta/learn`). Relative, no `..`. |
| `[learn] exclude_organization_ids` | `[]` | Work organization IDs. Their events are dropped before ranking. Replaces the old `organization_ids` key, which is now ignored with a note. |
| `[learn] exclude_owners` | `[]` | Marketplace repo owners whose skills are left out of the report. |
| `[learn] fallback_repo` | unset | `owner/name` repo where `learn:decide` files an issue when the skill's own repo is not writable. |
| `[learn] prometheus_url` | `http://127.0.0.1:9090` | Prometheus the report reads. |
| `[learn] loki_url` | `http://127.0.0.1:3100` | Loki the report reads. |
| `[learn] grafana_url` | `http://127.0.0.1:3000` | Grafana the report links to. |
| `[learn] otlp_url` | `http://127.0.0.1:4318` | OTLP endpoint that receives the `cta.learn.decision` event. |
| `[learn] min_sessions` | `3` | Fewest sessions a skill needs to become a recommendation candidate. |
| `[learn] followup_reports` | `4` | Reports a follow-up on a decision appears in before it ends. |
| `[owner] email` | unset | The owner address the CTA Digest is emailed to; `[learn.delivery] to` is the fallback. |
| `[monitor] watch` | `[]` | `owner/repo` entries the digest reports new releases for. |
| `[monitor.newsletters]` | unset | `senders`, `feeds`, `people`, `posts_per_day`, `label`: the newsletters, RSS or Atom feeds and X posts the morning digest scores. Skipped when unset. |
| `[principles] dir` | unset | Folder of your principles files, one Markdown file per subject. Its weighted topics score articles, and the plan, build and `create-skill` skills use its rules. Skipped when unset. |
| `[learn.delivery] to` | unset | The address `monitor:weekly-report` emails the weekly report to, and the fallback owner address for `core:deliver` when `[owner] email` is unset. |
| `[learn.delivery] channel` | `email` | Delivery channel. |
| `[learn.delivery] format` | `html` | Delivery format. |
| `projects` (top level) | `{}` | Repo path to slug table. The learn report scans each listed repo for broken skills and stale rules. |

If the file is missing or unreadable, CTA starts with the default persona and a one-line note.

The local telemetry stack (OpenTelemetry Collector, Prometheus, Loki, Tempo, Grafana), its nightly
backup and how to turn on Claude Code's telemetry export are in
[`telemetry/README.md`](telemetry/README.md).

## Tests

Run the full suite locally, in parallel:

```sh
uv run --with pytest --with pytest-xdist pytest -q -n 14
```

CI runs the same tests in one process. To run a few named files, leave out `-n`:

```sh
uv run --with pytest pytest -q tests/test_skill_budgets.py
```

## Contributing / releases

Commits follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`,
`docs:`, `chore:`; `!` or a `BREAKING CHANGE:` footer for breaking changes). On every push to `main`,
release-please keeps a release PR open that bumps each plugin's version (in its `plugin.json` and its
`.claude-plugin/marketplace.json` entry) and its `CHANGELOG.md`. Merging that PR tags the release.

Pull requests need the `tests` check (the CI workflow) to pass before merging to `main`.

## Credits

Parts of CTA are adapted from [Cole Medin's skills](https://github.com/coleam00/skills) and
[superpowers](https://github.com/obra/superpowers). The logistics plugin also draws on
[jezweb/claude-skills](https://github.com/jezweb/claude-skills) (`parcel-tracking`),
[jkeen/tracking_number_data](https://github.com/jkeen/tracking_number_data) (vendored detection data) and
[ljmerza/tracking-numbers](https://github.com/ljmerza/tracking-numbers); see its README. See `NOTICE`.
Licensed under MIT.

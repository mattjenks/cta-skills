# CTA telemetry stack

Local Docker Compose stack that receives Claude Code's native OpenTelemetry export:
OpenTelemetry Collector -> Prometheus (metrics), Loki (logs, via native OTLP), Tempo (traces),
plus a rotating JSONL archive of every signal, and Grafana with a provisioned **CTA Skills** dashboard.

## Start / stop

```sh
docker compose -f telemetry/compose.yaml up -d      # start (Colima or Docker Desktop must be running)
docker compose -f telemetry/compose.yaml down       # stop; data is kept
uv run telemetry/smoke_test.py                      # exit 0 if log, trace, metric and archive landed, with no private text
```

If the stack is down, Claude Code behaves normally; it just exports nothing.

## Enable Claude Code telemetry export

Claude Code exports nothing until telemetry is turned on. Add these keys under `"env"` in
`~/.claude/settings.json` (merge with any `env` block already there), then start a new session:

```json
{
  "env": {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "OTEL_METRICS_EXPORTER": "otlp",
    "OTEL_LOGS_EXPORTER": "otlp",
    "OTEL_TRACES_EXPORTER": "otlp",
    "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "1",
    "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
    "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:4318",
    "OTEL_LOG_TOOL_DETAILS": "1",
    "OTEL_LOG_USER_PROMPTS": "1",
    "OTEL_METRICS_INCLUDE_VERSION": "true"
  }
}
```

**Privacy:** `OTEL_LOG_USER_PROMPTS=1` records the text of your prompts, with contact details
masked (see [Privacy](#privacy)). Loki keeps it for 90 days and backups keep it for 7 days. It is
optional: drop the key to log prompt lengths only. Without `OTEL_LOG_TOOL_DETAILS=1`, skill names from
third-party plugins are anonymized, so the dashboard cannot tell those skills apart.

## Ports (all bound to 127.0.0.1 only)

| Port | Service |
|---|---|
| 4317 / 4318 | OTLP gRPC / HTTP (Collector) |
| 3000 | Grafana |
| 9090 | Prometheus |
| 3100 | Loki |
| 3200 | Tempo |

## Grafana

Open <http://127.0.0.1:3000/d/cta-skills>. Anonymous Viewer access is on (localhost only). To edit,
sign in as `admin`; the password comes from `CTA_GRAFANA_ADMIN_PASSWORD`, defaulting to the
**local-only** value `cta-local-only`. Set the variable if the machine is shared.

The dashboard's "Installed skills" variable is a fixed list (`core:create-skill`,
`core:create-hook`, `core:config-audit`); edit it in `grafana/dashboards/cta-skills.json`.

## Where data lives

Under `~/.local/share/cta/telemetry/` (override with `CTA_DATA`): `archive/`, `prometheus/`,
`loki/`, `tempo/`, `grafana/`.

| Store | Retention |
|---|---|
| Loki | 90 days (`retention_period: 2160h`, compactor retention on) |
| Prometheus | 400 days |
| Archive | collector `file` exporter writes `archive/otel.jsonl` (JSON, uncompressed), rotating at 100 MB; rotated files get timestamped names and are pruned after 3 days (`max_days`). The nightly backup copies them off by mtime date. |

Metrics reach Prometheus with dotted names underscored and the unit appended, e.g.
`claude_code_cost_usage_USD_total`, `claude_code_token_usage_tokens_total` (label `skill_name`).
Delta counters from Claude Code are converted to cumulative by the collector.
Log attributes land in Loki as structured metadata (`event_name`, `skill_name`, ...). Claude Code's
`event_name` values are bare (`skill_activated`, `tool_result`, `user_prompt`, `api_request`; the
log body carries the `claude_code.` prefix), and `skill_name` is plugin-namespaced
(`core:create-skill`) in both Loki and Prometheus.

## Drift enrichment

```sh
uv run telemetry/enrich_drift.py --since 26h    # 30m, 26h, 7d
```

Reads `~/.claude/projects/**/*.jsonl` (never calls a model), derives one episode per skill
invocation with an outcome (`success`, `drifted`, `abandoned`) and drift signals, and posts each as
a `cta.skill_episode` log (`service_name="claude-code"`, attributes `skill`, `skill_short`,
`outcome`, `signals`, `turns`, `start`, `end`, `duration_ms`). Records are stamped with the run
time, since Loki rejects entries far behind the newest in a stream; use `start`/`end` for when the
episode happened. A per-transcript high-water mark in `~/.local/share/cta/state/drift.json`
advances only after the Collector accepts the POST; with the Collector down it exits 1 and writes
nothing. Episodes in a transcript still being written wait until they have two follow-up prompts
or the file has been idle for 5 minutes.

## Privacy

**The archive contains prompt text** (`claude_code.user_prompt`) and is private. Never commit it,
share it or sync it to a shared location. Loki holds the same content.

Before anything is stored, the collector (`transform/private` in `otelcol.yaml`):

- masks email addresses, phone numbers and street addresses in prompts as `[email]`, `[phone]` and
  `[address]`;
- deletes replies, tool inputs, full commands, file paths and error text. It keeps skill, subagent
  and MCP tool names;
- deletes your account's email address (`user.email`) from every event, span and metric. Account ids such
  as `user.id` stay.

Names stay. An unusual address or phone number can get through. `smoke_test.py` fails when its
made-up phone number or reply is stored.

## Nightly backup and schedules (launchd)

Set the destination in `~/.config/cta/config.toml` (no personal path lives in the repo):

```toml
[telemetry]
backup_dir = "~/Backups/cta-telemetry"   # any folder, e.g. one inside a synced drive
```

Three user agents live in `telemetry/launchd/`: `net.cta.drift-enrich` (02:00, `--since 26h`),
`net.cta.telemetry-backup` (02:30) and `net.cta.telemetry-health` (at login: within one 5-minute
budget waits for Docker, then runs `smoke_test.py` until it passes, since containers come up after
Docker does; notifies **only on failure** and logs the last attempt's output). All set `CTA_UNATTENDED=1`, so the
notify hook stays silent.

```sh
telemetry/launchd/install.sh     # substitutes __REPO__ / __HOME__, writes ~/Library/LaunchAgents, bootstraps
telemetry/launchd/uninstall.sh   # boots them out and removes the installed plists
launchctl kickstart gui/$(id -u)/net.cta.telemetry-backup    # run one now
```

Logs: `~/.local/share/cta/logs/<label>.log`.

**Login autostart for containers:** run Colima at login with `brew services start colima`
(containers already have `restart: unless-stopped`).

**What the backup does:** `uv run --script telemetry/backup.py [--day YYYY-MM-DD]` writes one zip of
each thing below. Each zip has mode 600. It is built as a temporary file, checked, then renamed into
place, so a failed copy leaves no partial file. A same-day re-run replaces that day's zips. Sources are
never modified.

| What | Zip, relative to `backup_dir` |
|---|---|
| Rotated telemetry | `<name>.jsonl.zip`, written once |
| Live telemetry | `otel-live-<day>.jsonl.zip`, cut at the last whole line |
| Learn reports and decision log | `../learn/learn-<day>.zip`, holding `reports/` and `verdicts.jsonl` |
| Plugin and Grafana databases | `../<folder>/<stem>-<day>.zip`, holding `<stem>.db` |
| [Design files](#design-files) | `../designs/<design id>-<day>.zip` |
| Order photos | `../orders/photos/<order>-<day>.zip` |

**How long copies stay:** 7 days. A copy dated more than 7 days before the run is deleted, only after
that night's copy of the same thing succeeds. The newest copy always stays. The same rule covers older
plain `.jsonl` and `.db` copies. Files with other names are never deleted, including the plain
`learn/reports/` and `learn/verdicts.jsonl` that earlier versions wrote. Older rotated copies stay until the
archive holds a rotated file from the last 7 days. Design and photo zips count the 7 days differently;
see [Design files](#design-files).

With nothing new in the telemetry archive it logs "nothing to back up". With `backup_dir` unset, a
copy failure or any other error it exits 1, prints the cause (including any problem reading
`config.toml`) to stderr, and raises a macOS notification "CTA telemetry backup failed: <reason>". One
failed backup never stops the others.

**Learn:** the zip holds the files for every report date in `index.json` (in `[learn] reports_dir`,
default `~/.local/share/cta/learn/reports`) and the decision log beside that folder (`verdicts.jsonl`,
or `decisions.jsonl` until learn renames it). Symlinks are never copied. The run writes no learn zip,
deletes no learn copy and reports why when:

- the last backup has a decision log, and the local one is missing, not a plain file or shorter
- the last backup has reports, and no report date is found locally

**Databases:** each SQLite database is copied with SQLite's online backup and checked with
`PRAGMA integrity_check`. Each plugin database is found with the plugin's own `[<plugin>] dir` rule. A
missing database is skipped; a corrupt one notifies and exits 1. `DATABASES` in `backup.py` lists them,
and a test fails when a plugin opens a database the list lacks. The fabrication plugin also backs up
`fab.db` after each write.

### Design files

The backup copies the fabrication workspace (`[fabrication] workspace`, default `~/ai-3d-printing`)
and the order photos (`photos/` in the orders folder). Symlinks, `.blend1` and `.DS_Store` files are
left out.

- **One zip per design.** A design is a folder named `<YYYY-MM-DD>-<name>`. A file belongs to the
  design that is, or starts, a folder or file name in its path. Other files go in `other-<day>.zip`.
- **One zip per order** for photos, from `photos/<order>/`. A photo outside an order folder goes in
  `other-<day>.zip`.
- **Only changes are copied.** A group is zipped when a file's path, size or modified time changed, or
  its last zip is no longer the newest one in the backup folder. `file-backup.json` in
  `~/.local/share/cta/state` records this.
- **Old zips** go 7 days after a newer one replaced them, and only on a run that zipped the group or
  confirmed it unchanged. A design or order with no files left keeps its zips.

The run reports the reason, exits 1 and keeps the earlier zips when:

- a folder or file cannot be read: no design (or no order) is zipped or deleted
- a file changes while it is copied: that group is tried again on the next run
- the workspace is missing or has no files, and designs were backed up before

If you removed every design on purpose, delete the `designs` entry from `file-backup.json` to stop that
last report.

**Restore:** unzip the copy you want, then copy the file to the plugin's folder. For example, unzip
`research/research-<day>.zip` and copy `research.db` to `~/.local/share/cta/research/`. For design
files, unzip into the workspace folder. For order photos, unzip into the orders folder's `photos/`.

On a new Mac:

- Restore databases before the first nightly run. A new, empty database is backed up like any other,
  and older copies are deleted after 7 days.
- Restore both `reports/` and `verdicts.jsonl` from the newest `learn/learn-<day>.zip` to
  `<[learn] reports_dir>/reports/` and `<[learn] reports_dir>/verdicts.jsonl` (default
  `~/.local/share/cta/learn`) before the first learn run, so dismissed items stay dismissed.

The telemetry files are plain JSONL (OTLP JSON from the collector's file exporter). Unzip the needed
`otel-*.jsonl.zip` files into `~/.local/share/cta/telemetry/archive/` for reference or `jq` analysis.
Re-ingesting into Loki or Prometheus is a manual step; the archive is the raw record, not a database
dump.

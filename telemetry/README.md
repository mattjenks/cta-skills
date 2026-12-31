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
  and MCP tool names.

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

**What the backup does:** `uv run --script telemetry/backup.py [--day YYYY-MM-DD]` copies rotated
archive files dated on or before the day that are not yet at the destination, plus a snapshot of the
live file as `otel-live-<YYYY-MM-DD>.jsonl` (replaced on a same-day re-run). Each copy goes to a temp
file, is verified by size and SHA-256, then renamed, so a failed copy leaves no partial file. The
source is never modified. After a successful run only the 7 newest `otel-live-*.jsonl` snapshots
are kept at the destination; rotated copies are never pruned. With nothing to copy it logs
"nothing to back up" and exits 0. With `backup_dir` unset, a copy failure or any other error it
exits 1, prints the cause (including any problem reading `config.toml`) to stderr, and raises a
macOS notification "CTA telemetry backup failed: <reason>".

**Learn reports:** after the telemetry copy the same run mirrors the 5 newest weekly learn reports
(`<date>.json`, `.md`, `.html`, `.delivery.json`, plus `index.json`) from the local reports folder
(`[learn] reports_dir`, default `~/.local/share/cta/learn/reports`) to `learn/reports/` beside
`backup_dir` (for `~/Backups/CTA/telemetry`, that is `~/Backups/CTA/learn/reports`). Dates come from
`index.json` and must be real `YYYY-MM-DD` dates; symlinks are never copied. Report-named files at the
destination for older dates are deleted; other files there are left alone. A missing local folder is
success. A failure here notifies but never stops the telemetry copy or its pruning, and the run exits 1.

**Verdict log:** the same run copies `verdicts.jsonl` (the learn decisions, beside `reports/` in
the local folder; `decisions.jsonl` until learn renames it) to `learn/verdicts.jsonl` beside
`backup_dir`. Only a plain file is copied, and only
when it is at least as large as the backup; the log is append-only, so a shorter local file (a reset
folder or a new Mac) never overwrites it. A missing local file is success, the backup is never
deleted, and a failure notifies without stopping the other copies.

**Databases:** the same run copies every SQLite database with SQLite's online backup, checks each
copy with `PRAGMA integrity_check`, and keeps the newest 30 dated copies of each beside
`backup_dir`: `inventory/inventory-<day>.db`, `fabrication/fab-<day>.db`,
`logistics/logistics-<day>.db`, `research/research-<day>.db` and `grafana/grafana-<day>.db`. Each plugin database is found with the
plugin's own `[<plugin>] dir` rule. A missing database is skipped; a corrupt one notifies and exits 1
without stopping the others. `DATABASES` in `backup.py` lists them, and a test fails when a plugin
opens a database the list lacks. The fabrication plugin also backs up `fab.db` after each write.

**Restore:** to restore the verdict log on a new Mac, copy `learn/verdicts.jsonl` from the backup
folder to `<[learn] reports_dir>/verdicts.jsonl` (default `~/.local/share/cta/learn/verdicts.jsonl`;
an older backup named `learn/decisions.jsonl` restores the same way)
before the first learn run, so dismissed items stay dismissed. The telemetry files are plain JSONL (OTLP JSON from the collector's file exporter). Copy the
needed `otel-*.jsonl` / `otel-live-*.jsonl` files from the backup folder back into
`~/.local/share/cta/telemetry/archive/` for reference or `jq` analysis. Re-ingesting into Loki or
Prometheus is a manual step; the archive is the raw record, not a database dump.

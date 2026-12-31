# See how your skills perform

Record what Claude Code does on your Mac and view it in Grafana. You can see which skills run, what they cost,
how long they take and where they fail.

**Needs:** a clone of this repo, Docker (Colima or Docker Desktop) and `uv`. The nightly jobs need macOS.

## Steps

### 1. Start the stack

```sh
git clone https://github.com/mattjenks/cta-skills.git
cd cta-skills
docker compose -f telemetry/compose.yaml up -d
```

This runs the OpenTelemetry Collector, Prometheus, Loki, Tempo and Grafana. Every port is open to your machine
only.

### 2. Turn on the export

Add the `env` block from the [telemetry reference](../../telemetry/README.md#enable-claude-code-telemetry-export)
to `~/.claude/settings.json`. Then start a new session.

**Privacy:** `OTEL_LOG_USER_PROMPTS` records the text of your prompts on this machine. Email addresses, phone
numbers and street addresses are masked, and replies and tool inputs are deleted. Your account's email address
is deleted from every event, span and metric. Names stay, and an unusual address or phone number can get through. Leave that key out to record prompt lengths only.

### 3. Test it

```sh
uv run telemetry/smoke_test.py
```

It exits with 0 when a log, a trace, a metric and the archive all
arrived, with the made-up phone number and reply removed.

### 4. Set up the nightly jobs

Set a backup folder in `~/.config/cta/config.toml`:

```toml
[telemetry]
backup_dir = "~/Backups/cta-telemetry"
```

Then install the jobs:

```sh
telemetry/launchd/install.sh
```

| Job | When | What it does |
|---|---|---|
| Drift enrichment | 02:00 | Marks each skill run as a success, drifted or abandoned. |
| Backup | 02:30 | Copies telemetry, reports, plugin databases, design files and order photos to your backup folder. |
| Health check | Login | Runs the smoke test and notifies you only when it fails. |

## Read the dashboard

Open <http://127.0.0.1:3000/d/cta-skills>.

| To find out | Look at |
|---|---|
| Which skills never run | Invocations in range (red = zero) |
| Which skills cost the most | Cost by skill; Tokens by skill and type |
| Which skills go wrong | Outcomes by skill; Drift signals; Tool failures |
| Where time goes | Tool duration; Skill episode duration |
| How builds are going | Builds per week; Fix rounds per build |

The "Installed skills" list on the dashboard is fixed. Edit it in
[`cta-skills.json`](../../telemetry/grafana/dashboards/cta-skills.json) to match the skills you use.

## What to do next

The dashboard shows the numbers. The `learn` plugin turns them into recommendations. See
[Improve how you work](process-improvement.md).

## More detail

[Telemetry reference](../../telemetry/README.md): ports, retention, backup, restore and privacy.

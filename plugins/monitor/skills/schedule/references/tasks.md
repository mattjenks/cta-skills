# Scheduled tasks

Local time. One cron per task: the scheduled-tasks tool takes one `cronExpression`.

| Task ID | Title | Cron | Prompt file | Digest args |
| --- | --- | --- | --- | --- | --- |
| `cta-digest-am` | CTA Digest (morning) | `0 6 * * *` | `digest-prompt.md` | `--newsletters` |
| `cta-digest-pm` | CTA Digest (after lunch) | `45 12 * * *` | `digest-prompt.md` | — |
| `cta-weekly-report` | CTA weekly report | `0 7 * * 1` | `weekly-prompt.md` | — |

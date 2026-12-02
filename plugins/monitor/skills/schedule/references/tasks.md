# Digest tasks

Local time. One cron per task: the scheduled-tasks tool takes one `cronExpression`.

| Task ID | Title | Cron | Prompt file |
| --- | --- | --- | --- |
| `cta-digest-am` | CTA Digest (morning) | `0 6 * * *` | `digest-prompt.md` |
| `cta-digest-pm` | CTA Digest (after lunch) | `45 12 * * *` | `digest-prompt.md` |

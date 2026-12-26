# Improve how you work

Get a weekly report on how your skills, notes and rules are holding up. Accept a recommendation, and CTA files the
issue to fix it.

**Plugins:** `learn` and `monitor`, plus `core` for the email and `build` for the fixes.

## Before you start

1. Set up [telemetry](telemetry.md). The report reads from it.
2. Install the plugins:

   ```text
   /plugin install learn@cta
   /plugin install monitor@cta
   ```

3. Install `gh` and `gitleaks`. `/learn:decide` uses them to file issues safely.
4. Add your email and repos to `~/.config/cta/config.toml`:

   ```toml
   [owner]
   email = "you@example.com"

   [projects]
   "~/Development/my-app" = "my-app"
   ```

## The weekly loop

### 1. Get the report

`/monitor:schedule` sets up a Monday 07:00 run. To get one now:

```text
/monitor:weekly-report
```

It runs three skills and emails you the result:

| Skill | What it covers |
|---|---|
| `/learn:kb-audit` | Facts in your notes that are no longer true |
| `/learn:rules-drift` | Rules and skill files that no longer match the repo |
| `/learn:report` | How your skills performed, with recommendations |

### 2. Decide

Open the `/cta-reports` pane, or decide in chat with the ID from the report:

```text
/learn:decide 2026-11-23-R2 accept
/learn:decide 2026-11-23-R3 reject we need the extra check
```

| Decision | Result |
|---|---|
| Accept | Files a GitHub issue |
| Defer | Records it for later |
| Reject | Records your reason and does not suggest it again |

### 3. Fix

| Finding | Skill |
|---|---|
| An accepted recommendation | `/build:fix-issue <number>` |
| Stale facts in your notes | `/learn:kb-fix` |
| A skill that needs work | `/core:create-skill refactor <path>` |

### 4. Check the result

The next reports follow up on each decision, so you can see whether the change helped.

## When something goes wrong

| You ask | Skill |
|---|---|
| "Why was the last session slow?" or "why did it cost so much?" | `/learn:diagnose-session latest` |
| "How did that build go?" | `/build:retro` |
| "Which rules in CLAUDE.md are still needed?" | `/learn:ablate` |

`/learn:ablate` spends real usage. It shows an estimate first and runs only after you approve it.

## Make a lesson stick

| You want | Skill |
|---|---|
| A repeatable procedure | `/core:create-skill` |
| A guarantee, such as "never edit this folder" | `/core:create-hook` |
| A rule for future designs and builds | `/core:update-principles` |

See [Build your own skills and guardrails](extending-cta.md).

## More detail

[Learn reference](../../plugins/learn/README.md): each check, the report files and the config.

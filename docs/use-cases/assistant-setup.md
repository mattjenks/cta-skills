# Set up your assistant

Give Claude Code a voice, a memory and a set of rules. Each new session then starts knowing who you are and
how you work.

**Plugins:** `core`, plus `monitor` for the schedule.

## Before you start

- Install [uv](https://docs.astral.sh/uv/). Every hook and script runs through it.
- Install `gh` and sign in if you want a private GitHub copy of your knowledge base.

## Steps

### 1. Install the core plugin

```text
/plugin marketplace add mattjenks/cta-skills
/plugin install core@cta
```

Start a new session. The `core` hooks now run:

| Hook | What it does |
|---|---|
| Session context | Loads your persona and context files at the start of each session. |
| Secrets guard | Blocks reads of secret files, environment dumps and recursive force deletes. |
| Notify | Shows a macOS notification when a long turn ends or Claude needs you. |

### 2. Create your knowledge base

```text
/core:init-kb ~/notes
```

This creates a git repo with template files and records its path as `kb` in your config. The planning and build
skills write their documents there. The skill asks before the first commit and before it creates a GitHub repo.

Fill in these files first:

| File | Holds |
|---|---|
| `USER.md` | Who you are |
| `SOUL.md` | How the assistant should behave |
| `BOUNDARIES.md` | What it may do freely, what it must ask about, and what it must never do |

### 3. Load those files in every session

Add them to `~/.config/cta/config.toml`:

```toml
persona = "~/notes/personas/me.md"    # optional; omit for the bundled "CTA" voice
context = ["~/notes/BOUNDARIES.md", "~/notes/SOUL.md", "~/notes/USER.md"]
kb = "~/notes"
```

Keep these files short. They load into every session, and CTA drops content that goes over its size cap.

### 4. Write your principles

```text
/core:init-principles
```

The skill asks what you build, which tools you use and what goes wrong most often. It then suggests topics and
rules, and writes only what you approve.

- The planning and build skills follow the **rules**.
- The morning digest scores articles against the **topics**.

Run `/core:update-principles` to add or change one rule. It writes only after you approve the exact text.

### 5. Set the writing style

```text
/core:personalize
```

This turns on the Plain Direct output style. It also prints matching instructions to paste into claude.ai.

### 6. Turn on the schedule

First set up the parts you want in the email: [packages](logistics.md), [articles](staying-current.md) and the
[weekly report](process-improvement.md). Then run this in the Claude desktop app:

```text
/monitor:schedule
```

It creates three tasks: a digest at 06:00, a digest at 12:45, and a weekly report on Monday at 07:00.
A run missed while the app is closed happens at the next launch.

## Check that it works

1. Start a new session and ask "who are you, and what are your boundaries?" The answer should match your files.
2. If the session shows `[cta] missing: <path>`, fix that path in the config.

## Skills used

| Skill | Use it to |
|---|---|
| `/core:init-kb` | Create the knowledge base |
| `/core:init-principles` | Create starter principles files |
| `/core:update-principles` | Add or change one rule |
| `/core:personalize` | Set the output style |
| `/monitor:schedule` | Create or update the scheduled tasks |

## More detail

- [Configuration](../configuration.md): the settings and where each one is described.
- [Principles format](../../plugins/monitor/README.md#principles): topics, weights and scoring.

# Build your own skills and guardrails

Turn something you keep explaining into a skill, and something that must never happen into a hook.

**Plugins:** `core`, plus `learn` to test your instructions.

## Pick the right tool

| You want | Use | Why |
|---|---|---|
| Claude to follow a procedure you reuse across projects | A skill | It loads only when needed. |
| Something to always or never happen | A hook | It runs every time, whatever Claude remembers. |
| Claude to know a convention in one repo | That repo's `CLAUDE.md` | It loads in every session there. |
| A rule for all your designs and builds | A [principle](assistant-setup.md#4-write-your-principles) | The planning and build skills read it. |

## Before you start

`/core:create-skill` and `/core:create-hook` put their work in a CTA plugin, so it is versioned and tested. Work
from your own clone or fork of this repo:

```sh
git clone https://github.com/mattjenks/cta-skills.git
```

## Create a skill

```text
/core:create-skill create meeting-notes
```

1. Answer its questions: the phrases that should start the skill, the steps, the result and the common mistakes.
2. It writes the skill and two or three test cases.
3. It runs the cases with and without the skill, to show the skill makes a difference. These runs use real usage.
4. It tunes the description, so the skill starts when it should.

To improve one you have:

```text
/core:create-skill refactor plugins/core/skills/deliver/SKILL.md
```

It moves long detail into reference files and keeps the behavior the same.

## Add a guardrail

```text
/core:create-hook never edit files in the migrations folder
```

1. Confirm the exact paths, commands or patterns to match.
2. It writes the tests first, then the hook.
3. It wires the hook into the plugin and runs the test suite.
4. Try the blocked action in a live session to see the hook work.

| You want to | Example |
|---|---|
| Block an action | "never let Claude edit the migrations folder" |
| Require a check before Claude finishes | "don't stop until the tests pass" |
| React after an action | "log every command" |

A hook runs with your access on every matching event. Review it as you would review CI config.

## Remove rules that no longer help

Instructions pile up. Test which ones still matter:

```text
/learn:ablate ~/Development/my-app
```

Give it one real task from that repo. It runs the task with and without your always-loaded instructions, then
grades each rule. It shows an estimate first, and spends usage only after you approve. One task is one data point,
so treat the result as a lead.

## Keep them working

[Telemetry](telemetry.md) shows how often each skill runs and how it ends. The
[weekly report](process-improvement.md) recommends fixes.

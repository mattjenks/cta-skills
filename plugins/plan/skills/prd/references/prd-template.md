# PRD template

Copy this into `prd.md`. It says what and why only; how goes to the project's `design.md`. Replace each
placeholder; write `TBD — needs owner` for anything not yet settled and list it under Open questions.

```markdown
# <Project name>: PRD

Status: draft

## Problem and why

<Who has the problem, how they cope today, why now.>

## Users and needs

<Each kind of user and what they need.>

## Product capabilities

<The few things the product lets people do, in plain words.>

## Features

<What delivers each capability. One bullet per feature, naming its ID from the table below.>

## Success criteria

<Each one measurable, with how it is measured.>

## Non-goals

<What this is deliberately not. No IDs here; non-goals are not requirements.>

## Open questions

<What the owner has not settled.>

## Requirements

| ID | Requirement | Stage |
| --- | --- | --- |
| F1 | <A feature, as a testable sentence> | <stage> |
| N1 | <A non-functional requirement, measurable> | <stage> |
```

IDs are immutable and never reused: a removed row stays, marked dropped. A new row takes the next free
number.

## Pointer form

Use this when the PRD lives in another repo:

```markdown
# <Project name>: PRD

Status: draft

Lives in: <repo> at <path>

<One line on what it covers.>
```

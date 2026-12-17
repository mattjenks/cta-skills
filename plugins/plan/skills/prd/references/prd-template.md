# PRD template

Copy this into `prd.md`. It says what and why only; how goes to the project's `design.md`. Replace each
placeholder; write `TBD — needs owner` for anything not yet settled and list it under Open questions.
Write every term so the readers named under Users and needs understand it: "write or replace", not
"upsert". A small project can keep a section to one line, but keeps every section.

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

## What it records

<What the product keeps, by area, in plain words: the things it tracks, how they relate (levels, what
attaches to what, what survives a rename), the fixed lists of values a state or category may take (a
proposal until the owner approves), and a number for each collection that grows. Field types and
storage stay in design.md.>

## How work flows

<Each flow in plain words: how things arrive, the order of steps, what happens when a step fails, and
what must never happen at a step. A flow with a decision or a loop gets a Mermaid diagram; a straight
chain stays as text.>

## Questions it must answer

<Required. The questions users will ask, in their words, each with what a correct answer must carry.
This table is the acceptance test list. Then name what a user can call or ask for to get these answers.>

| # | Question | A correct answer carries |
| --- | --- | --- |
| Q1 | <"Which meals did we skip last week?"> | <The list with its as-of date; missing data said to be missing, never shown as zero> |

<For each number the product reports: what an unanswered or not-applicable item counts as, whether the
total it divides by changes, and whether the answer says how much was actually measured.>

## Metrics

<The measurements that must exist, grouped by what they tell you: data health, system health, outcome
quality. How each is computed goes to design.md.>

## Trust and limits

<Fill in when the product acts on its own, answers from data, or holds personal data. Otherwise write
`Not applicable` with one line on why.>

- **May and may not**: a list of what the automation may do and what only a person may do.
- **Where answers come from**: each answer says its source, how fresh it is, how strong the evidence is
  and whether a person checked it. A weaker grade keeps its label all the way to the answer.
- **Missing and withheld**: data nobody holds is reported as missing. Data the asker may not see is
  invisible, with no count or marker.
- **Privacy**: what it may read, what it keeps and for how long, what it logs, and what enforces each
  (an access scope is a stronger promise than a rule in code).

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

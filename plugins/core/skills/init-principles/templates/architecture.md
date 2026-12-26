# Architecture

How systems and data fit together.

## Topics

| Weight | Topic |
|---|---|
| high | Designing agent systems: skills, subagents, memory and tools |
| high | Splitting work between code and AI models |
| medium | Designing software that is easy to change |

## Rules

- **ARCHITECTURE-1. Reuse before building.** Look for a library, tool or product that already does
  it.
- **ARCHITECTURE-2. Code calculates, models judge.** Use code for counting, dates and file changes.
- **ARCHITECTURE-3. Keep settings out of code.** Names, paths and accounts come from a config file.
- **ARCHITECTURE-4. Keep each fact in one place.** Link to it from everywhere else.
- **ARCHITECTURE-5. Choose the simplest design that works.** Each extra part needs a stated reason.
- **ARCHITECTURE-6. Deliver in usable steps.** Each step gives someone something they can use.
- **ARCHITECTURE-7. Put one adapter in front of each outside service.** Then it can be replaced.

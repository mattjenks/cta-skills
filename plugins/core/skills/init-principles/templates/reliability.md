# Reliability

Failing, recovering and reporting.

## Topics

| Weight | Topic |
|---|---|
| high | Making unattended agents and scheduled jobs dependable |
| high | Recovering from failed or repeated runs |
| medium | Logs, metrics and alerts |

## Rules

- **RELIABILITY-1. Report every failure.** One failed step does not stop the others or stay silent.
- **RELIABILITY-2. Make steps safe to repeat.** A second run does no harm and pays for nothing
  twice.
- **RELIABILITY-3. Never overwrite a file you cannot read.** Stop and report it.
- **RELIABILITY-4. Replace a file in one move.** Write a temporary copy, then swap it in.
- **RELIABILITY-5. Check the live state before reporting it.** Say so when it could not be checked.
- **RELIABILITY-6. Find the cause before trying again.**
- **RELIABILITY-7. Set a time limit on every outside call.** Add a spending limit when it costs
  money.
- **RELIABILITY-8. Back up data that cannot be made again.** Test that it can be restored.

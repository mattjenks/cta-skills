# PRD review checklist

Run each test against the draft before the review stop. A failed test is a gap: fill it, or mark it
`TBD — needs owner` and list it under Open questions. Never invent content to pass a test.

1. **Records.** A reader can list what the product keeps, by area, without opening the design.
2. **Flows.** Every flow (arrival, order of steps, failure handling, forbidden steps) is named in plain
   words.
3. **Diagrams.** Every flow with a decision or a loop has a diagram, and every diagram shows a decision
   or a loop.
4. **Questions.** Someone could build the test plan from the question table alone, without asking what
   a good answer looks like. The table is never empty.
5. **Metrics.** The metrics are named and grouped: data health, system health, outcome quality.
6. **Surface.** A reader knows what a user can call or ask for.
7. **Shape.** The PRD says what the things are, how many levels there are, what attaches where, and what
   survives a rename.
8. **Fixed lists.** Every list of allowed values is named, its starting values marked as a proposal,
   with whether an entry is retired or deleted.
9. **Numbers on missing input.** Every reported number says what missing or not-applicable input counts
   as, and whether the answer says how much was measured.
10. **May and may not.** The automation's limits are a list, not one sentence.
11. **Source and grade.** A figure in an answer can be traced, and says how much to trust it.
12. **Missing and withheld.** Both rules are stated, separately.
13. **Privacy.** Read scope, retention and logging are each stated, with what enforces them.
14. **Scale.** Each collection that grows carries a number.
15. **Reader's words.** Every term reads plainly to the audience under Users and needs.
16. **Principles.** Every principle the product touches is a requirement, a limit, or named in the summary as
    left for the design. Passes when no principles are configured.

Tests 10 to 13 pass with `Not applicable` and a reason when the product does not act alone, answer from
data, or hold personal data.

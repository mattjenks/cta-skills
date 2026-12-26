# Performance

Speed and cost.

## Topics

| Weight | Topic |
|---|---|
| high | Making AI coding sessions and builds faster |
| high | Lowering model and token cost |
| medium | Faster test suites |

## Rules

- **PERFORMANCE-1. Measure before and after.** Change the slowest step first.
- **PERFORMANCE-2. Do independent work at the same time.**
- **PERFORMANCE-3. Run the tests for what changed.** Run the full suite before merging.
- **PERFORMANCE-4. Use the smallest model that does the job well.**
- **PERFORMANCE-5. Load only what the step needs.** Pass a path instead of the content.
- **PERFORMANCE-6. Turn repeated AI work into code.** Do this when the answer always has the same
  form.
- **PERFORMANCE-7. Never skip a test or a review to go faster.**

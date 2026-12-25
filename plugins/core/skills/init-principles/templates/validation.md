# Validation

Tests and reviews.

## Topics

| Weight | Topic |
|---|---|
| top | Testing and reviewing AI-written code |
| high | Evaluating prompts, skills and agents |
| medium | Tests that stay useful as code changes |

## Rules

- **VALIDATION-1. Write the test first and see it fail.** Then make it pass.
- **VALIDATION-2. Test behavior.** Leave the steps inside free to change.
- **VALIDATION-3. Test bad input, lost connections and second runs.**
- **VALIDATION-4. Make one small call to the real service early.** Documents can be wrong.
- **VALIDATION-5. Keep tests away from live data.** Use a temporary copy.
- **VALIDATION-6. Have someone else review the work.** A second agent counts.
- **VALIDATION-7. Turn each escaped mistake into a test.**
- **VALIDATION-8. Say what was not tested.**

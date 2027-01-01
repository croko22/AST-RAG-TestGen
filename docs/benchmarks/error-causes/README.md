# Causes of the compile errors that free repair leaves

Each error in `../free-repair/errors.csv` (449 files, 2,918 errors) is checked against the
facts that the June 2026 prompt could hold.

| Verdict | Errors | Files with any | Files with only this |
|---|---|---|---|
| Fact was in the prompt | 1,192 | 202 | 88 |
| Fact was not in the prompt | 638 | 95 | 30 |
| Library or JDK | 322 | 99 | 28 |
| Invented name | 50 | 13 | 2 |
| Error in the test code itself | 156 | 72 | 42 |
| Undetermined | 560 | 196 | 90 |

Between 30 and 131 files fail only for reasons that more context could explain: the upper
figure includes the undetermined errors.

## Limits

- **Not validated.** Nobody has checked the verdicts by hand. `labels.csv` holds 100 errors
  for two people to label.
- `june-delivered.csv` is a reconstruction of the June prompts, which were not saved.
- `per-error.csv` has the verdict of each error.

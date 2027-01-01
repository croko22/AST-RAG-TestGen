# Free repair of the saved tests

Fixed rules, with no model call, applied to the 829 saved tests of six projects. The steps are
cumulative and each one starts from the files that still fail.

| Step | Files that compile | Passing tests (% of written) | Line coverage, all saved | Mutation score, all saved |
|---|---|---|---|---|
| As generated | 196 (23.6%) | 1,281 (14.4%) | 14.7% | 10.8% |
| Format fixes | 297 (35.8%) | 1,895 (21.3%) | 22.7% | 15.5% |
| Missing imports | 380 (45.8%) | 2,532 (28.5%) | 27.5% | 18.9% |
| Removal of broken test methods | 641 (77.3%) | 3,825 (43.0%) | 41.2% | 26.4% |

"All saved" divides by the 829 files, so a file that does not compile or run counts as zero.

## Reading the numbers

- **Removal deletes tests.** A file "compiles" after this step with fewer methods than the model wrote.
- **The measured means fall** as files are recovered (line coverage 75.8% to 60.2%): the
  recovered files cover less of their class than those that already compiled.
- **Files without a line figure** (74 of the 641 that compile): 57 have no mutants, 12 others
  ran without a line figure, 3 timed out and 2 gave no JUnit summary. They count as zero in
  "all saved".
- The "as generated" row equals the published effectiveness results.
- A test run may take 120 s here, against 45 s in `scripts/measure_effectiveness.py`.

## Files

`summary.csv` (the table), `per-test.csv` (one row per saved test) and `errors.csv` (compile
errors left after the imports). To reproduce them, see `docs/replication.md`.

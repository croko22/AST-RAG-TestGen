# Results by model and prompt

**On the same classes, the human tests detect 73.3% of the mutants and the generated tests 57.8% (62 classes). Line and method coverage are closer: 81.6% against 74.8%, and 80.4% against 79.4% (69 classes).** But only 196 of the 829 generated tests compile, and these averages leave out the rest.

| Tests | Model | Prompt | Compile % | Branch % | Line % | Method % | Mutation % |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| Compiling only | Llama 3.3 70B | AST context | 23.6 | 62.8 (109) | 75.8 (161) | 78.4 (161) | 64.5 (139) |
| Compiling only | human | – | 100.0 | 74.8 (239) | 80.6 (275) | 81.3 (275) | 69.8 (270) |
| Same 70 classes | Llama 3.3 70B | AST context | 100.0 | 64.1 (59) | 74.8 (69) | 79.4 (69) | 57.8 (62) |
| Same 70 classes | human | – | 100.0 | 84.3 (59) | 81.6 (69) | 80.4 (69) | 73.3 (62) |
| All 829, failures as 0 | Llama 3.3 70B | AST context | 23.6 | 11.9 (576) | 16.3 (750) | 16.8 (750) | 12.4 (721) |

In brackets: how many tests the average covers. [table.md](table.md) is the full table with test smells, and `table.csv` has every column.

**The compiling-only averages describe easier classes.** The classes whose test compiles have a median of 36 lines of code, against 68.5 for the others. Do not extend these percentages to the other 633 tests.

## Rules for each average

Every average is a mean over tests, one class per test.

| `scope` in `table.csv` | Which tests count |
| --- | --- |
| `compiled` | Tests that compile **and** have a value. |
| `all_saved` | All saved tests. A failure counts as 0. Classes with nothing to measure are left out. |
| `all_saved_strict` | All 829 saved tests. Classes with nothing to measure also count as 0. |
| `same_classes_compiled` | Classes with a human test and a generated test that compiles. A metric uses a class only if both tests have a value. |
| `same_classes_all` | All 281 classes with a human test, with the `all_saved` rule. |

- **Nothing to measure** means no lines, no branches, no methods or no mutants, decided for each metric. An interface without code is an example. [classes.csv](../effectiveness/classes.csv) counts them without running the tests, so the rule also works for tests that do not compile.
- The class of 18 saved tests could not be identified or measured. They count as failures.
- **Why `all_saved` leaves classes out:** no test can cover a class without lines, so a 0 there says nothing about the model. The strict values are 8.3 branch, 14.7 line, 15.2 method and 10.8 mutation.
- **Failures** are tests that do not compile, do not finish, or have no passing method for PIT to use.
- In `compiled`, 14 tests have no mutation score because none of their methods pass. They are left out, which favours the generated tests. In `all_saved` they count as 0.

## Human row

281 classes have a runnable human test in their project. The [effectiveness page](../effectiveness/README.md#human-tests) says how they were found and run, and which ones were left out. The first human row covers other classes than the generated row, so use the same-classes rows to compare.

Human tests come from six mature libraries. Some are large: many inherit methods from a shared base class.

## Test smells

The columns are averages per file, from the [test smells page](../test-smells/README.md): AR Assertion Roulette, EH Exception Catching Throwing, EA Eager Test, UT Unknown Test, MNT Magic Number Test.

- **Files that were not measured are left out**, never counted as zero: 61 of the 829 saved files could not be parsed. All 196 that compile were measured.
- **Larger files collect more smells**, so the table shows the number of tests per file next to them: 9.34 in generated files that compile and 11.59 in human files.
- The detector only sees tests written in the file itself. 17 human files have all their tests in a base class and are left out. For the others, smells in inherited tests are not counted.
- Lazy Test is only in the CSV, because the detector counts calls and not tests. Mystery Guest and Resource Optimism are also only there, because they are close to zero and partly false.

## Comparing with AgoneTest

The format follows Tables IV and V of [AgoneTest](https://arxiv.org/abs/2511.20403). These rows are **reported by its authors, on another dataset**, and were not reproduced here:

| Model | Prompt | Compile % | Branch % | Line % | Method % | Mutation % |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Llama 3.1 70B | zero-shot | 9.8 | 71.2 | 80.3 | 84.9 | 32.0 |
| Llama 3.1 70B | few-shot | 7.1 | 79.8 | 85.6 | 90.3 | 89.2 |
| human | – | 100 | 48.7 | 73.2 | 74.0 | 40.4 |

Compare them only with the compiling-only row. The paper contradicts itself: the note of Table IV says that failed builds count as 0, and Section V-A says that they are left out. An average that counts failures as 0 cannot be higher than the compile rate, so the second must be true.

## Rebuild

```bash
python scripts/build_results_table.py
```

It reads stored CSV files only. `runs.csv` has one line per model and prompt, with the paths of its files. **To add a run, add a line.** The `smells` path can be empty, and without `human.csv` the table is built without the human rows and says so.

For a new run, `measure_effectiveness.py` takes `--compile-rate <per-test.csv>` and `--output <folder>`. Run it once as it is and once with `--what classes`.

## Limits

- There is one model and one prompt. Without a run that has no context, the table does not show the effect of the AST context.
- The 281 classes with a human test are not a random sample of the 812 classes: 179 are from commons-collections4.

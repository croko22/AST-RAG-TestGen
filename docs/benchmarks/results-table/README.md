# Results by model and prompt

**The tests that compile cover 75.8% of the lines and detect 64.5% of the mutants of their class. Counting every saved test, those values are 14.7% and 10.8%.** [table.md](table.md) has every metric, and `table.csv` has the same values for scripts.

No model is called. The table joins the stored results of [compile rate](../compile-rate/README.md), [effectiveness](../effectiveness/README.md) and [test smells](../test-smells/README.md).

## Which tests each table counts

| Table | `scope` in `table.csv` | Tests behind each average |
| --- | --- | --- |
| Compiling tests only | `compiled` | The tests that compile and have a value |
| All saved tests, failures count as 0 | `all_saved` | Every saved test. Classes with nothing to measure, such as interfaces without lines, are left out |
| All saved tests, classes with nothing to measure also count as 0 | `all_saved_strict` | Every saved test, without exceptions. This is a lower bound |
| Same classes, compiling tests only | `same_classes_compiled` | Classes with a human test and a generated test that compiles |
| Same classes, failures count as 0 | `same_classes_all` | Every class with a human test |

The number in brackets is how many tests are behind the average. Both rows of a "same classes" table use the same classes for each value.

## Columns

- **Method %** is the share of methods that run at least once. JaCoCo also counts constructors and static initializers.
- **Mutation %** uses only the test methods that pass, because PIT requires it.
- **Smells** are averages per file: AR Assertion Roulette, EH Exception Handling, EA Eager Test, UT Unknown Test, MNT Magic Number Test.

## How to compare

- **With human tests:** use the "same classes" tables. The first table compares different classes, and the generated tests that compile belong to smaller ones.
- **With AgoneTest:** use the compiling tests only. Its paper describes its averages in two ways, and its values fit that one. The [test smells page](../test-smells/README.md) explains why.
- **The effect of the AST context:** this table cannot show it. There is no run without context yet.

## Rebuild

```bash
python scripts/build_results_table.py
```

Each line of `runs.csv` names a model, a prompt and the CSV files of one run. To add a run, add a line.

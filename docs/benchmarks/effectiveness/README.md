# Effectiveness of the tests that compile

**The tests that compile cover 75.8% of the lines and detect 64.5% of the mutants of their class. Counting every saved test, line coverage is 14.7%, because only 196 of 829 compile.**

| Project | Saved | Compile | All methods pass | Methods that pass | Line % | Branch % | Method % | Mutation % | Line % over all saved |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| commons-cli | 14 | 0 | 0 | – | – | – | – | – | 0.0 |
| commons-collections4 | 337 | 121 | 50 | 850 of 1196 | 72.1 | 65.9 | 75.2 | 64.6 | 21.0 |
| ice4j | 170 | 13 | 5 | 43 of 75 | 86.2 | 66.0 | 84.6 | 81.0 | 5.1 |
| jsoup | 82 | 15 | 3 | 124 of 169 | 75.2 | 48.7 | 79.7 | 54.6 | 13.7 |
| morel | 140 | 24 | 7 | 125 of 188 | 83.7 | 53.7 | 86.5 | 61.9 | 10.8 |
| rtree | 86 | 23 | 12 | 139 of 191 | 81.8 | 66.0 | 82.7 | 66.3 | 19.0 |
| **Total** | **829** | **196** | **77** | **1281 of 1819** | **75.8** | **62.8** | **78.4** | **64.5** | **14.7** |

The tests are the June 2026 files with `meta/llama-3.3-70b-instruct` that [compile](../compile-rate/README.md). Percentages are means over classes. The [results table](../results-table/README.md) compares them with human tests.

## How to read it

- **Line %** and **Method %** have 161 values and **Branch %** 109: the other classes have no executable lines or no branches, such as interfaces.
- **Mutation %** has 139 values. PIT uses only the methods that pass. In 15 more classes with lines, no method passes; counting them as zero gives 58.2%.
- **Method %** is the share of methods that run at least once. JaCoCo also counts constructors and static initializers.
- **Line % over all saved** counts a file that does not compile, or has no value, as zero. It is a lower bound.
- The first failure is an assertion in 47 of the 118 files that fail, and a Mockito error or failed verification in 49.
- One test (`TailListTest`) does not finish within 45 seconds, so it has no result.

## Files

| File | Content |
| --- | --- |
| `per-test.csv`, `summary.csv` | The 196 saved tests that compile. |
| `classes.csv` | What the class of each of the 829 saved tests has to cover: lines, branches, methods and mutants. Empty for 18 tests whose class could not be identified. |
| `human.csv` | The project's own test of the same classes. |
| `human-smells/` | [Test smells](../test-smells/README.md) in those human tests. |
| `human.stability.csv`, `human.stability-ice4j.csv` | Second runs of human tests, described below. |

`no_mutants` in the `problem` column means that PIT itself reported "No mutations found". It is not a failure. 35 generated tests and 11 human tests have it.

## Do the values repeat?

**Generated tests: yes.** The 196 tests were run three times: for the first publication, on 28 December with 6 jobs and on 31 December with 4 jobs. The seven tests with a timed-out mutant were then repeated alone. Every published value is the same as in the first publication.

One value differed in one run. `ice4j/run_0169/CredentialsManagerTest` killed 7 of 12 mutants in the 28 December rerun, and 6 in the other two runs and in five repeats alone. The published value is 6. The states of its mutants were not saved in that rerun, so the cause is not proven; a false time-out, as explained next, is likely.

**Human tests: yes, except for ice4j.** PIT counts a mutant that times out as killed. By default it stops a test about 4 seconds after its normal time. The ice4j libraries include the Kotest engine, which scans the whole classpath each time a test starts. On a busy computer that takes longer, so every mutant that the test reaches looks killed. `NonceAttributeTest` alone kills 19 of 23 mutants in two of two runs. With six copies at once, all six runs gave 22 kills, and all of them were time-outs.

The first human run used 6 jobs on a computer that was at about 100% CPU. It was checked with 2 jobs:

| Group | Classes | Scores that changed | Mean change, points |
| --- | ---: | ---: | ---: |
| Random sample, seed 48 | 30 | 0 | 0.00 |
| Measured while another job ran 12 compilers | 20 | 3, all ice4j | -0.59 |
| All ice4j classes | 15 | 12 | -5.98 |

The two groups that are not random overlap in the three ice4j classes. The random sample has no ice4j class. The first run did not save which mutants timed out, so classes could not be chosen that way.

**Rule.** The script applies these steps, and no value is edited by hand:

1. A test that times out, or has a mutant that times out, runs again alone, PIT then waits 30 seconds more than normal instead of 4, and the Kotest scan is off. The second result is published.
2. If a value still differs from the published file, the test runs five more times in the same way. The most common result is published, and `per-test.repeats.csv` or `human.repeats.csv` lists all the values. There is no such file now, because nothing differed at this step.

All 15 ice4j human tests were measured again with these rules, and `human.csv` has those values. Their kills are the same as in the check with 2 jobs. This lowers the human mutation score from 70.2% to 69.8%. The other 275 come from the first run. Their `timed_out` column is empty because that run did not record it. 47 of them were measured again, without any change.

## Human tests

A class has a human test if its own package in `src/test/java` has a `FooTest`, `TestFoo` or `FooTests`. 290 classes have such a file. In 9 of them JUnit finds nothing to run, because the file is an abstract base class or only has helpers. That leaves **281 classes**, of 812 different classes in the saved tests.

- All 290 files compile. `javac` also compiles the helper classes that they use, and the test resources are on the classpath. Each test runs in a copy of its project, because some read files by relative path.
- Test methods fail in 5 classes. Three are commons-collections `PropertiesFactory` classes: they load a file with the system class loader, which cannot see it under the JUnit console (4 of 19 methods each). morel's `MainTest` (9 of 128 not passing) and `ShellTest` (18 of 21) expect Unix line ends and files; they were run on Windows.
- PIT leaves out the test methods that fail. So the mutation score of these five classes is a lower bound.
- Limits are 180 seconds for the tests and 900 for PIT, against 45 and 150 for the generated tests, because human tests are larger.

## Reproduce

Needs git, Maven and JDK 17. It makes no model calls. Run the compile rate script first, because this one reuses the projects that it builds.

```bash
python scripts/measure_compile_rate.py --workdir /tmp/compile-rate --jobs 10
python scripts/measure_effectiveness.py --workdir /tmp/compile-rate --jobs 4
python scripts/measure_effectiveness.py --workdir /tmp/compile-rate --jobs 4 --what classes
python scripts/measure_effectiveness.py --workdir /tmp/compile-rate --jobs 4 --what human
python scripts/measure_effectiveness.py --workdir /tmp/compile-rate --jobs 2 --what stability
python scripts/measure_test_smells.py --workdir /tmp/test-smells --sources /tmp/compile-rate/src \
  --tests docs/benchmarks/effectiveness/human.csv --output docs/benchmarks/effectiveness/human-smells
```

The generated tests took 18 minutes with 4 jobs, and the human tests about an hour with 6 jobs on a busy computer. Each result is saved at once: run the same command again to continue a stopped run.

It runs each test alone and unmodified with JUnit, JaCoCo 0.8.12 and PIT 1.17.0 (default mutators).

## Limits

- The classes with a test that compiles are smaller: a median of 36 lines of code, against 68.5 for the others. Do not extend these percentages to the classes whose tests failed.
- There is no run without context, so these numbers do not show the effect of the AST context.

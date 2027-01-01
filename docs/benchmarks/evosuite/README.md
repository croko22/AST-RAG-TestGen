# EvoSuite baseline

EvoSuite 1.2.0 on the same classes as the model arms, measured with the same tools ([#51](https://github.com/croko22/AST-RAG-TestGen/issues/51)). No model calls.

## HumanEval-Java, 104 subjects

Three seeds. Averages per subject, then over the seeds.

| | Measured here (mean of 3 seeds) | Seeds 1 / 2 / 3 | Reported by the authors |
| --- | ---: | ---: | ---: |
| Subjects processed | 104 of 104 | 104 / 104 / 104 | not stated |
| Compile | 100.0% | 100 / 100 / 100% | not stated |
| Line coverage | 96.9% | 96.8 / 97.0 / 97.0% | 95.6% |
| Branch coverage | 95.8% | 95.7 / 95.9 / 95.9% | 93.4% |
| Method coverage | 99.8% | 99.8 / 99.8 / 99.8% | not stated |
| Mutation score | 69.3% | 68.8 / 69.9 / 69.3% | 69.5% |
| Mutants per subject | 11.2 (1,167 in total) | same in each seed | 11 |

"Reported by the authors" is the EvoSuite row of Table I of [MUTGEN](https://arxiv.org/abs/2506.02954) (v8). "Processed" means that EvoSuite wrote a suite with tests. No run failed, so the averages over processed and over all subjects are equal.

**Pass rate: every test method passed (598, 631 and 611 for the three seeds). Do not compare it with the pass rate of a model.** EvoSuite writes its assertions from what the code does now, so its tests nearly always pass, also when the code is wrong.

The averages vary little between seeds. Single subjects vary more: 55 of the 104 got the same mutation score in all three seeds, and the largest difference on one subject was 80 points.

### The difference from the published values

Line is 1.3 points higher, branch 2.4 points higher and mutation 0.2 points lower. **The cause could not be established.** What is known:

| | Here | MUTGEN |
| --- | --- | --- |
| EvoSuite and Java | 1.2.0 on JDK 11 | 1.2.0 runtime and Java 11 in the [artifact's `pom.xml`](https://github.com/Amocy-Wang/MUTGEN/blob/69dd37ddfab16b8c5efd22117dc3d213ab05418d/HumanEval-Java_fromscratch/pom.xml) |
| Time | 150 s of search. With start-up, minimization and assertions, a median of 162 to 213 s per seed | "150" s. The paper calls it a budget in the text and total runtime in Table I |
| Seeds | 1, 2, 3 | Three runs; seeds not stated |
| JaCoCo | 0.8.12 | 0.8.8 in the artifact |
| Mutation | PIT 1.17.0, default mutators | PIT, `DEFAULTS` group |
| Machine | Windows 11, 20 logical processors, shared | Linux, 56 cores |

- If their 150 s is total runtime, EvoSuite had more time here. That could explain the higher coverage. It was not tested.
- The mutant count agrees, so the mutation scores are measured on a similar set.
- The seed means differ by 1.1 points of mutation score at most. The paper says its EvoSuite mutation scores hardly varied across three runs.
- The 104 subjects are those where MUTGEN and EvoSuite do not both reach 100% mutation score (see [the dataset notes](../humaneval-java/README.md)). That choice depends on their EvoSuite run, not on ours.

## 30 project classes

The classes of the context pilot ([#50](https://github.com/croko22/AST-RAG-TestGen/issues/50)), **one seed**: the HumanEval-Java seeds took the machine time first, and more can follow. These are the classes on which the model arms will be measured. **There are no published values for them.** All numbers are measured here.

| | Processed classes | All 30, failures as 0 | 26 classes with code, failures as 0 |
| --- | ---: | ---: | ---: |
| Classes | 23 | 30 | 26 |
| Compile | 100.0% (23) | 76.7% (30) | 88.5% (26) |
| Line coverage | 75.4% (23) | 57.8% (30) | 66.7% (26) |
| Branch coverage | 67.9% (20) | 50.3% (27) | 59.1% (23) |
| Method coverage | 84.4% (23) | 64.7% (30) | 74.7% (26) |
| Mutation score | 55.3% (22) | 42.0% (29) | 48.7% (25) |

In brackets, the classes in each average. A class with no branches or no mutants is left out of that average, unless EvoSuite failed on it. The last column leaves out four interfaces with no executable code, which no tool can cover. Use the middle column when the model arms count them as 0, and the last one when they leave them out.

Over all classes, PIT made 1,141 mutants in the processed ones and 686 were killed. The 7 failed classes have no mutant count, and count as 0.

**Pass rate: 626 of 626 test methods (100%), not comparable with a model's**, for the reason above.

| Project | Processed | Line | Branch | Mutation |
| --- | ---: | ---: | ---: | ---: |
| commons-cli | 4 of 5 | 77.4% | 77.8% | 66.3% |
| commons-collections4 | 4 of 5 | 66.2% | 66.8% | 57.5% |
| ice4j | 3 of 5 | 10.9% | 4.2% | 2.0% |
| jsoup | 5 of 5 | 78.1% | 60.1% | 51.2% |
| morel | 4 of 5 | 66.2% | 62.4% | 55.4% |
| rtree | 3 of 5 | 48.0% | 31.2% | 21.4% |

Per project, failures count as 0, interfaces included. Five classes per project are too few to compare projects.

### Classes that EvoSuite could not process

| Class | Cause |
| --- | --- |
| `OrderedBidiMap`, `Tracer`, `Geometry`, `Line` | `no_test_goals`: interfaces with no executable code |
| `IceMediaStream` | `scaffolding_failed`: EvoSuite generated 2 tests, then dropped them in its own JUnit check, which failed with `Could not initialize class java.util.logging.LogRecord$CallerFinder` |
| `Parser` | `no_tests_generated`: 0 tests for 390 goals. The class is abstract |
| `PeerReflexiveCandidate` | `no_tests_generated`: 0 tests for 18 goals. Cause not found |

### Changes to the classpath

Two jars on the morel classpath hold classes newer than Java 11 (`jackson-core-2.20.1`, `jline-3.25.0`). EvoSuite stops on the first one it reads, before testing any morel class. The script copies those jars without these classes, which Java 11 cannot load anyway. The built projects are only read.

## Machine load

EvoSuite searches for a fixed wall-clock time, and PIT counts a timed-out mutant as killed. So **a busy machine changes the results.** Other Java builds ran on this machine at the same time.

| | HumanEval seed 1 | HumanEval seed 2 | HumanEval seed 3 | Project classes |
| --- | --- | --- | --- | --- |
| Parallel jobs | 4, then 3 | 3, then 2 | 2 | 3 |
| Runs | 104 | 104 | 104 | 30 |
| Whole-machine CPU during generation, mean of the runs | 63% | 54% | 51% | 56% |
| Lowest and highest run | 42%, 80% | 20%, 72% | 16%, 77% | 47%, 67% |

CPU was sampled every 30 s. Every HumanEval run with a mean above 80% was repeated, whatever its result. No project run was above it. The run was also paused while other work kept the CPU high.

The 32 repeated runs show the effect:

| Same 32 subjects and seeds | Mean CPU | Line | Branch | Mutation |
| --- | ---: | ---: | ---: | ---: |
| First run | 86% | 97.8% | 95.8% | 69.0% |
| Repeated run | 53% | 97.8% | 95.8% | 70.1% |

The tables above use the repeated runs. The first runs are not in the CSV files.

## Test smells

Average smelly test methods per suite, with the detector of [test-smells](../test-smells/README.md). Smells not listed are 0.

| | Assertion Roulette | Duplicate Assert | Eager Test | Exception Handling | Lazy Test | Magic Number |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| HumanEval-Java (312 suites) | 0.41 | 0.01 | 0.21 | 5.90 | 5.33 | 1.31 |
| Project classes (23 suites) | 5.26 | 1.35 | 17.17 | 27.22 | 63.22 | 5.39 |

Sensitive Equality is 0.57 on the project classes. Classes without a suite have no smells to count. A suite has 5.9 test methods on average on HumanEval-Java and 27 on the project classes. Every EvoSuite method declares `throws Throwable`, which the detector counts as Exception Handling.

## Setup

| Download | SHA-256 | Checked against |
| --- | --- | --- |
| `evosuite-1.2.0.jar` | `0bc0062fdec70c35089ad736c9b88ccf87308c2f0aaaafe43176f3c4a89ddeba` | First download (GitHub publishes none) |
| `evosuite-standalone-runtime-1.2.0.jar` | `cc856a6d02b391367d2a4516346c699c67e4b4a370203471df1f3d78b46b74dc` | First download |
| Temurin JDK 11.0.33.1+1, Windows zip | `e4018284a707cbf7b76ac0daaaa8cfad256fb3282a4b0c1d8b2da2e8f3d14fcb` | Adoptium |
| `junit-4.13.2.jar` | `8e495b634469d64fb8acfa3495a065cbacc8a0fff55ce1e31007be4c16dc57d3` | Maven Central (SHA-1) |
| `hamcrest-core-1.3.jar` | `66fdef91e9739348df7a096aa384a5685f4e875584cce89386a7a47251c4d8e9` | Maven Central (SHA-1) |

The [EvoSuite release](https://github.com/EvoSuite/evosuite/releases/tag/v1.2.0) is LGPL. The script downloads it; nothing is committed or installed.

**JDK.** 11 is used for generation, compiling, tests, JaCoCo and PIT. JDK 8 cannot load the HumanEval classes, which are compiled for Java 11. `JAVA_HOME` is set only for the child processes: EvoSuite starts its client JVM from it.

**Settings.** EvoSuite's defaults (DynaMOSA), plus the seed and the 150 s budget, and:

| Setting | Why |
| --- | --- |
| `-Duse_separate_classloader=false` | **With the default, JaCoCo reports 0% coverage.** It only changes an annotation in the written test. Checked on `id_0`: 0 of 6 lines before, 6 of 6 after. PIT killed 9 of 10 mutants both ways. |
| `-Dnew_statistics=false` | Reporting progress to the master process aborted the run on two project classes. `QueryParser` worked with the setting in a direct check. |

The tests run with the JUnit console launcher on the ordinary classpath. With the suite in the launcher's own class loader, every test failed with a `LinkageError`.

**Limits** that only stop a stalled process: generation 750 s, tests 300 s, PIT 900 s. The model arms use 45 s and 150 s. A run that hits one is repeated alone.

## Reproduce

Windows only, because the pinned JDK is the Windows one. Run from the repository root, with Git and a JDK and Maven on `PATH` for the dataset and the smell detector.

```bash
python scripts/prepare_humaneval_java.py
python scripts/run_evosuite.py --workdir C:/tmp/evosuite-baseline \
    --humaneval datasets/humaneval-java --seeds 1 2 3 --jobs 3
# The projects must be built by scripts/measure_compile_rate.py first.
python scripts/run_evosuite.py --workdir C:/tmp/evosuite-baseline \
    --classes docs/benchmarks/evosuite/real-classes.csv \
    --sources C:/tmp/compile-rate/src --seeds 1 --jobs 3
```

A stopped run continues where it was. The CSV files here are written only when every run is done. Results differ between machines, because the search is limited by time.

| File | Content |
| --- | --- |
| [`humaneval-per-class.csv`](humaneval-per-class.csv) | One row per subject and seed |
| [`humaneval-summary.csv`](humaneval-summary.csv) | Averages per seed, over processed and over all subjects |
| [`real-per-class.csv`](real-per-class.csv), [`real-summary.csv`](real-summary.csv) | The same for the 30 project classes |
| [`real-classes.csv`](real-classes.csv) | The list of those classes |

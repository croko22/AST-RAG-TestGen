# EvoSuite baseline

EvoSuite 1.2.0 on the same classes as the model arms, measured with the same tools ([#51](https://github.com/croko22/AST-RAG-TestGen/issues/51)). No model calls.

## HumanEval-Java, 104 subjects

**One seed so far** (seed 1). Seeds 2 and 3 are not run yet. Averages per subject.

| | Measured here (1 seed) | Reported by the authors |
| --- | ---: | ---: |
| Subjects processed | 104 of 104 | not stated |
| Compile | 100.0% | not stated |
| Line coverage | 96.8% | 95.6% |
| Branch coverage | 95.7% | 93.4% |
| Method coverage | 99.8% | not stated |
| Mutation score | 68.8% | 69.5% |
| Mutants per subject | 11.2 (1,167 in total) | 11 |

"Reported by the authors" is the EvoSuite row of Table I of [MUTGEN](https://arxiv.org/abs/2506.02954) (v8). "Processed" means that EvoSuite wrote a suite with tests. No subject failed, so the averages over processed and over all subjects are equal.

**Pass rate: 598 of 598 test methods (100%). Do not compare it with the pass rate of a model.** EvoSuite writes its assertions from what the code does now, so its tests nearly always pass, also when the code is wrong.

### The difference from the published values

Line is 1.2 points higher, branch 2.3 points higher and mutation 0.7 points lower. **The cause could not be established.** What is known:

| | Here | MUTGEN |
| --- | --- | --- |
| EvoSuite and Java | 1.2.0 on JDK 11 | 1.2.0 runtime and Java 11 in the [artifact's `pom.xml`](https://github.com/Amocy-Wang/MUTGEN/blob/69dd37ddfab16b8c5efd22117dc3d213ab05418d/HumanEval-Java_fromscratch/pom.xml) |
| Time | 150 s of search. With start-up, minimization and assertions, a median of 213 s | "150" s. The paper calls it a budget in the text and total runtime in Table I |
| Seeds | 1 | Not stated |
| JaCoCo | 0.8.12 | 0.8.8 in the artifact |
| Mutation | PIT 1.17.0, default mutators | PIT, `DEFAULTS` group |
| Machine | Windows 11, 20 logical processors, shared | Linux, 56 cores |

- If their 150 s is total runtime, EvoSuite had more time here. That could explain the higher coverage. It was not tested.
- The mutant count agrees, so the mutation scores are measured on a similar set.
- Seed-to-seed variation is not measured yet. The paper says its EvoSuite mutation scores hardly varied across three runs.
- The 104 subjects are those where MUTGEN and EvoSuite do not both reach 100% mutation score (see [the dataset notes](../humaneval-java/README.md)). That choice depends on their EvoSuite run, not on ours.

## 30 project classes

Not run yet.

## Machine load

EvoSuite searches for a fixed wall-clock time, and PIT counts a timed-out mutant as killed. So **a busy machine changes the results.** Other Java builds ran on this machine at the same time.

| | Seed 1 |
| --- | --- |
| Parallel jobs | 4 for some runs, 3 for the others |
| Whole-machine CPU during generation, mean of the 104 runs | 63% (lowest run 42%, highest 80%) |

CPU was sampled every 30 s. Every run with a mean above 80% was repeated, whatever its result. This was measured on 19 of the repeated runs:

| Same 19 subjects and seed | Mean CPU | Line | Branch | Mutation |
| --- | ---: | ---: | ---: | ---: |
| First run | 84% | 96.8% | 93.5% | 67.6% |
| Repeated run | 61% | 96.8% | 93.5% | 69.4% |

The tables above use the repeated runs. The first runs are not in the CSV files.

## Test smells

Average smelly test methods per suite, with the detector of [test-smells](../test-smells/README.md). Smells not listed are 0.

| | Assertion Roulette | Duplicate Assert | Eager Test | Exception Handling | Lazy Test | Magic Number |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| HumanEval-Java | 0.40 | 0.01 | 0.22 | 5.75 | 5.28 | 1.33 |

A suite has 5.75 test methods on average. Every EvoSuite method declares `throws Throwable`, which the detector counts as Exception Handling.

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
| `-Dnew_statistics=false` | Reporting progress to the master process aborted the run on the two project classes it was seen on. It worked without it. |

The tests run with the JUnit console launcher on the ordinary classpath. With the suite in the launcher's own class loader, every test failed with a `LinkageError`.

**Limits** that only stop a stalled process: generation 750 s, tests 300 s, PIT 900 s. The model arms use 45 s and 150 s. A run that hits one is repeated alone.

## Reproduce

Windows only, because the pinned JDK is the Windows one. Run from the repository root, with Git and a JDK and Maven on `PATH` for the dataset and the smell detector.

```bash
python scripts/prepare_humaneval_java.py
python scripts/run_evosuite.py --workdir C:/tmp/evosuite-baseline \
    --humaneval datasets/humaneval-java --seeds 1 --jobs 3
```

A stopped run continues where it was. The CSV files here are written only when every run is done. Results differ between machines, because the search is limited by time.

| File | Content |
| --- | --- |
| [`humaneval-per-class.csv`](humaneval-per-class.csv) | One row per subject and seed |
| [`humaneval-summary.csv`](humaneval-summary.csv) | Averages per seed, over processed and over all subjects |
| [`real-classes.csv`](real-classes.csv) | The 30 project classes of the context pilot |

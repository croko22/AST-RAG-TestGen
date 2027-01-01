# Format fixes and missing context

**Adding the missing package line and removing Markdown fences raises the compile rate of the saved tests from 23.6% to 35.8%: 297 of 829 files instead of 196. No model is called.** Of the 101 recovered files, 46 pass completely.

## Format fixes

| Project | Saved | As generated | + package line | + code only | % of saved |
| --- | ---: | ---: | ---: | ---: | ---: |
| commons-cli | 14 | 0 | 2 | 2 | 14.3 |
| commons-collections4 | 337 | 121 | 151 | 151 | 44.8 |
| ice4j | 170 | 13 | 52 | 52 | 30.6 |
| jsoup | 82 | 15 | 26 | 27 | 32.9 |
| morel | 140 | 24 | 38 | 38 | 27.1 |
| rtree | 86 | 23 | 27 | 27 | 31.4 |
| **Total** | **829** | **196** | **296** | **297** | **35.8** |

- As a control, the unmodified files give the [published status](../compile-rate/README.md) in 829 of 829 cases.
- No file that compiled before stops compiling.
- In the recovered files, 614 of 908 test methods pass. They cover 71.9% of the lines of their class on average (92 classes).
- One recovered file, `IndexUtilsTest`, has no result: it exhausts the memory of the JVM.

## Missing context

In the June 2026 runs, 35.6% of the project types that a class uses reached the prompt (1,366 of 3,840).

| Project types missing from the prompt | Files | Compile as generated | Compile after the fixes |
| --- | ---: | ---: | ---: |
| The class uses none | 95 | 53.7% | 66.3% |
| 0 | 112 | 37.5% | 49.1% |
| 1 | 235 | 28.1% | 43.0% |
| 2 or 3 | 190 | 14.7% | 32.1% |
| 4 or more | 181 | 5.0% | 9.4% |

Within the same project and a similar class size, tests with complete context compile more often (odds ratio 1.79, p = 0.012). **This is an association, not an effect**: no test was generated without context.

[Context coverage](../context-coverage/README.md) gives the same total by project and compares it with the current code.

## Causes of the remaining errors

532 files still fail after both fixes, with 1,763 different errors. For each error, `error_causes.py` finds the declaration that the test got wrong and checks whether the June prompt contained it.

**In 77 files (14.5%) some error needs a project declaration that was not in the prompt.** Adding the project types that a test names without importing them, or with a wrong package, and that were also absent, gives 187 files (35.2%). So better retrieval alone would not repair most files.

| Some error involves | Files | % of 532 |
| --- | ---: | ---: |
| A JDK, library or invented type | 201 | 37.8 |
| The class under test, whose whole source was in the prompt | 188 | 35.3 |
| The name of a project type that was not in the prompt | 131 | 24.6 |
| A type mismatch, which does not say what was misread | 111 | 20.9 |
| Syntax, or the test class itself | 78 | 14.7 |
| **A member of a project type that was not in the prompt** | **70** | **13.2** |
| Not classified | 60 | 11.3 |
| The name of a type that was in the prompt | 53 | 10.0 |
| A method of a type that was in the prompt | 28 | 5.3 |
| **A constructor, field or modifier of a type in the prompt, which never showed them** | **11** | **2.1** |

A file can be in several rows. The two rows in bold give the 77 files.

- **The counts are approximate.** The script reads names in the messages of `javac`. An AI system read one error from each of the 77 files and agreed with the script, but nobody has labelled a random sample by hand.
- Type mismatches are left out of the 77, so some files that lacked a declaration may be missing.
- An earlier version gave 79 files. It confused classes nested in the test, and JDK types such as `java.util.function.Predicate`, with project types of the same name.

## Files

| Script | Result |
| --- | --- |
| `format_fixes.py`, `CompileAll.java` | `format-fixes.csv`: status and first error of each variant |
| `run_recovered.py` | `recovered-tests.csv`: methods that pass and coverage |
| `context_per_class.py` | `context-per-class.csv`: types used and delivered, per class |
| `context_vs_compile.py` | Prints the context table and the odds ratios |
| `collect_error_inputs.py`, `ListErrors.java` | `compile-errors.csv`, `delivered-types.csv` and `project-types.csv` |
| `error_causes.py` | `error-causes.csv`: group of each error. Prints the table of causes |

## Reproduce

Needs JDK 17 and the workdir left by `scripts/measure_compile_rate.py` and `scripts/measure_effectiveness.py`, which is only read. Run from the root of the repository:

```bash
D=docs/benchmarks/format-fixes-and-context
python $D/format_fixes.py --repo . --workdir /tmp/compile-rate --output $D/format-fixes.csv
python $D/run_recovered.py --repo . --workdir /tmp/compile-rate --jobs 3
python $D/context_vs_compile.py --repo .
python $D/error_causes.py
```

`context_per_class.py` and `collect_error_inputs.py` need the June pipeline, so give them a checkout of commit `e0adca7`:

```bash
git worktree add ../june-code e0adca7
PYTHONHASHSEED=0 python $D/context_per_class.py --code ../june-code \
  --workdir /tmp/compile-rate --output $D/context-per-class.csv
PYTHONHASHSEED=0 python $D/collect_error_inputs.py --repo . --code ../june-code \
  --workdir /tmp/compile-rate --output $D
```

On Windows, also set `PYTHONUTF8=1`.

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

[Context coverage](../context-coverage/README.md) reports 26.4% for June 2026 because it uses a limit of 5 dependencies. The June batches set no limit, so the default of 10 applied, which gives the 35.6% used here.

## Files

| Script | Result |
| --- | --- |
| `format_fixes.py`, `CompileAll.java` | `format-fixes.csv`: status and first error of each variant |
| `run_recovered.py` | `recovered-tests.csv`: methods that pass and coverage |
| `context_per_class.py` | `context-per-class.csv`: types used and delivered, per class |
| `context_vs_compile.py` | Prints the context table and the odds ratios |

## Reproduce

Needs JDK 17 and the workdir left by `scripts/measure_compile_rate.py` and `scripts/measure_effectiveness.py`, which is only read. Run from the root of the repository:

```bash
D=docs/benchmarks/format-fixes-and-context
python $D/format_fixes.py --repo . --workdir /tmp/compile-rate --output $D/format-fixes.csv
python $D/run_recovered.py --repo . --workdir /tmp/compile-rate --jobs 3
python $D/context_vs_compile.py --repo .
```

`context_per_class.py` needs the June pipeline, so give it a checkout of commit `e0adca7`:

```bash
git worktree add ../june-code e0adca7
PYTHONHASHSEED=0 python $D/context_per_class.py --code ../june-code \
  --workdir /tmp/compile-rate --output $D/context-per-class.csv
```

On Windows, also set `PYTHONUTF8=1`.

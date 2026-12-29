# Effectiveness of the tests that compile

**The tests that compile cover 75.8% of the lines and detect 64.5% of the mutants of their class. Counting every saved test, line coverage is 14.7%, because only 196 of 829 compile.**

| Project | Saved | Compile | All methods pass | Methods that pass | Line % | Branch % | Mutation % | Line % over all saved |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| commons-cli | 14 | 0 | 0 | – | – | – | – | 0.0 |
| commons-collections4 | 337 | 121 | 50 | 850 of 1196 | 72.1 | 65.9 | 64.6 | 21.0 |
| ice4j | 170 | 13 | 5 | 43 of 75 | 86.2 | 66.0 | 81.0 | 5.1 |
| jsoup | 82 | 15 | 3 | 124 of 169 | 75.2 | 48.7 | 54.6 | 13.7 |
| morel | 140 | 24 | 7 | 125 of 188 | 83.7 | 53.7 | 61.9 | 10.8 |
| rtree | 86 | 23 | 12 | 139 of 191 | 81.8 | 66.0 | 66.3 | 19.0 |
| **Total** | **829** | **196** | **77** | **1281 of 1819** | **75.8** | **62.8** | **64.5** | **14.7** |

The tests are the June 2026 files with `meta/llama-3.3-70b-instruct` that [compile](../compile-rate/README.md). Percentages are means over classes.

## How to read it

- **Line %** has 161 values and **Branch %** 109: the other classes have no executable lines or no branches, such as interfaces.
- **Mutation %** has 139 values. PIT uses only the methods that pass. In 15 more classes with lines, no method passes; counting them as zero gives 58.2%.
- **Line % over all saved** counts a file that does not compile, or has no value, as zero. It is a lower bound.
- The first failure is an assertion in 47 of the 118 files that fail, and a Mockito error or failed verification in 49.
- One test (`TailListTest`) does not finish within 45 seconds, so it has no result.

## Reproduce

Needs git, Maven and JDK 17. It makes no model calls and took about 12 minutes with `--jobs 9`. Run the compile rate script first, because this one reuses the projects that it builds.

```bash
python scripts/measure_compile_rate.py --workdir /tmp/compile-rate --jobs 10
python scripts/measure_effectiveness.py --workdir /tmp/compile-rate --jobs 9
```

It runs each test alone and unmodified with JUnit, JaCoCo 0.8.12 and PIT 1.17.0 (default mutators). Results go to `per-test.csv` and `summary.csv` in this folder. A `no_mutation_report` problem means that PIT wrote no report: in the two cases checked by hand, the class had nothing to mutate.

## Limits

- The classes with a test that compiles are smaller: a median of 36 lines of code, against 68.5 for the others. Do not extend these percentages to the classes whose tests failed.
- There is no run without context, so these numbers do not show the effect of the AST context.

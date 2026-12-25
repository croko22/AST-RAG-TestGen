# Project context that reaches the prompt

**In the June 2026 runs, 26.4% of the project types used by a class reached the prompt, and only 5.3% of those in the same package. The current code finds 97.9%, so the limit on dependencies now decides how many are sent.** A limit of 30 sends 95.7%.

| Code | `--max-deps` | Same package | Other packages | All | Classes that get none |
| --- | ---: | ---: | ---: | ---: | ---: |
| June 2026 | 5 | 5.3% | 40.8% | 26.4% | 244 of 717 |
| Current | 5 | 69.4% | 49.1% | 57.3% | 15 of 717 |
| Current (default) | 10 | 86.0% | 70.1% | 76.5% | 15 of 717 |
| Current | 20 | 94.7% | 87.7% | 90.5% | 15 of 717 |
| Current | 30 | 98.4% | 93.9% | 95.7% | 15 of 717 |
| Current | No limit | 99.7% | 96.7% | 97.9% | 15 of 717 |

With a limit of 30 the context has a median of 3,405 characters, and 95% of the classes stay under about 63,000. With a limit of 10 the median is the same and 95% stay under about 33,000.

**The saved tests were not generated again.** The compile rate of 23.6% still describes the June 2026 prompts, and the effect of this change on it is unknown.

## By project

| Project | June, same package | June, other packages | Limit 30, same package | Limit 30, other packages |
| --- | ---: | ---: | ---: | ---: |
| commons-cli | 7 of 49 | 0 of 0 | 49 of 49 | 0 of 0 |
| commons-collections4 | 11 of 382 | 455 of 649 | 380 of 382 | 614 of 649 |
| ice4j | 38 of 402 | 30 of 481 | 393 of 402 | 473 of 481 |
| jsoup | 10 of 195 | 159 of 305 | 192 of 195 | 299 of 305 |
| morel | 13 of 387 | 161 of 574 | 376 of 387 | 511 of 574 |
| rtree | 4 of 141 | 126 of 275 | 141 of 141 | 248 of 275 |
| **Total** | **83 of 1,556** | **931 of 2,284** | **1,531 of 1,556** | **2,145 of 2,284** |

The June figures are in `summary.csv`. The others are in `current-limit-5.csv`, `current-limit-10.csv` and `current-limit-30.csv`.

## What was missing

[#26](https://github.com/croko22/AST-RAG-TestGen/issues/26) had these causes:

- Resolved dependencies were computed and then ignored
- Superclasses, interfaces and types used only inside methods were not collected
- Enums, records and annotations were indexed under the name of their last import
- Static imports and imports of nested classes were not matched to their file

Without a limit, 80 of 3,840 uses are still not found. Most are not real uses: a word in a string, or a library or nested class with the same name as a project class. A few are real, such as classes written with their full package name.

## How types are written

Until [#12](https://github.com/croko22/AST-RAG-TestGen/issues/12), the prompt left out constructors, `extends`, `throws`, enum constants and array parameters. The list of public methods that the model was told to use was wrong for 344 of 811 classes: 816 of 5,794 methods were missing or had the wrong number of parameters.

The declarations now come from the syntax tree. They match `javap` for all 1,422 types compiled from the six projects: 10,085 methods that are not private and 1,697 constructors, compared by name and number of parameters, without compiler-generated members.

## Reproduce

Run the [compile rate](../compile-rate/README.md) script first, because it clones the projects.

```bash
python scripts/measure_context_coverage.py --workdir /tmp/compile-rate \
    --max-dependencies 30 --output /tmp/summary.csv --types-output /tmp/types.csv
```

`types.csv` lists every used type as `in_prompt`, `over_limit` (dropped by the limit) or `not_resolved`.

The June figures come from the script and code at commit `e0adca7`, run with `PYTHONHASHSEED=0`. The code used in June gives nearly the same totals.

## Limits

- The 829 saved tests cover 817 distinct classes. Six have no source file with the same name and were skipped, which leaves 811.
- Type use is matched by name in the source, so the counts are approximate.
- A type counts as sent when its declaration is in the prompt.
- This shows missing context. It does not prove that missing context caused the compile errors.

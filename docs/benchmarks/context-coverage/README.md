# Project context that reaches the prompt

**Only 5.3% of the same-package types used by a class reach the prompt, against 40.8% of the types from other packages.** Of 717 classes that use other project types, 244 (34.0%) get none of them.

| Project | Classes | Use project types | Get none | Same package | Other packages |
| --- | ---: | ---: | ---: | ---: | ---: |
| commons-cli | 14 | 12 | 9 | 7 of 49 | 0 of 0 |
| commons-collections4 | 337 | 296 | 64 | 11 of 382 | 455 of 649 |
| ice4j | 161 | 146 | 99 | 38 of 402 | 30 of 481 |
| jsoup | 80 | 73 | 11 | 10 of 195 | 159 of 305 |
| morel | 134 | 114 | 37 | 13 of 387 | 161 of 574 |
| rtree | 85 | 76 | 24 | 4 of 141 | 126 of 275 |
| **Total** | **811** | **717** | **244** | **83 of 1,556** | **931 of 2,284** |

The causes and the fix are in [#26](https://github.com/croko22/AST-RAG-TestGen/issues/26).

## Reproduce

Run the [compile rate](../compile-rate/README.md) script first, because it clones the projects.

```bash
PYTHONHASHSEED=0 python scripts/measure_context_coverage.py --workdir /tmp/compile-rate
```

## Limits

- The 829 saved tests cover 817 distinct classes. Six have no source file with the same name and were skipped, which leaves 811.
- The script uses the current code. The code used for the June 2026 runs gives nearly the same totals.
- Type use is matched by name in the source, so the counts are approximate.
- Without `PYTHONHASHSEED`, results change slightly, because the prompt builder cuts an unordered set.
- This shows missing context. It does not prove that missing context caused the compile errors.

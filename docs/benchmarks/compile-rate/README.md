# Compile rate of the generated tests

**23.6% of the saved tests compile: 196 of 829 (95% CI 20.9–26.7).** The 98.0% generation rate in older reports only means that the model returned a file.

| Project | Attempts | Saved | Valid Java | Compile | % of saved |
| --- | ---: | ---: | ---: | ---: | ---: |
| commons-cli | 14 | 14 | 14 | 0 | 0.0 |
| commons-collections4 | 339 | 337 | 319 | 121 | 35.9 |
| ice4j | 174 | 170 | 162 | 13 | 7.6 |
| jsoup | 85 | 82 | 71 | 15 | 18.3 |
| morel | 150 | 140 | 115 | 24 | 17.1 |
| rtree | 88 | 86 | 85 | 23 | 26.7 |
| **Total** | **850** | **829** | **766** | **196** | **23.6** |

The tests come from the June 2026 runs with NVIDIA `meta/llama-3.3-70b-instruct`.

## Why they fail

Of the 633 failures, 63 are not valid Java and 570 are valid Java that `javac` rejects for other reasons. The most common first errors are an unresolved symbol (260) and access to a member that is not visible (159). In 19 files, the first error is a public class name that differs from the file name.

Two known problems may explain part of this, but their effect is not measured here:

- 809 of the 829 files have no package line, which alone can cause visibility errors.
- Much of the project context never reached the prompt; see [context coverage](../context-coverage/README.md).

## Reproduce

Needs git, Maven and a JDK (17 was used). It makes no model calls and took about 2.5 minutes with `--jobs 10`.

```bash
python scripts/measure_compile_rate.py --workdir /tmp/compile-rate --jobs 10
```

It clones each project at its upstream commit, builds it, and compiles each test alone, unmodified, with JUnit 5.10.2 and Mockito 5.11.0. Results go to `per-test.csv` and `summary.csv` in this folder.

If a project fails or a test cannot be measured, the other projects still run. The files in this folder are then left unchanged, the partial results go to `<workdir>/partial`, and the exit code is 1. Git and Maven commands stop after 15 minutes each.

## Limits

- 180 tests from commons-dbutils, commons-validator, cucumber-expressions and datafaker were not kept, so they cannot be measured.
- The unit is a whole file with about 11 tests. One error fails the file, so do not compare this rate directly with studies that count single methods.
- Compiling does not mean useful. See the [effectiveness](../effectiveness/README.md) of the 196 tests that compile.
- `summary.csv` gives the rate over saved files (23.6%) and over all attempts (23.1%). The table above uses saved files.

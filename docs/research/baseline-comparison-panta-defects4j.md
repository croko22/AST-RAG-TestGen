# Comparing with PANTA on real projects

Research for [#52](https://github.com/croko22/AST-RAG-TestGen/issues/52). Checked on 28 December 2026. No model calls were made.

## Recommendation

**Cite PANTA's published Llama 3.3 70B results on the same 130 classes. Do not run PANTA for now.**

- Run only our context arms on those classes, with Llama 3.3 70B. The class list and per-class line and branch coverage are public ([class list][list], [results][cov]).
- It needs 260 model calls for two arms and one repeat. The authors' PANTA run took about 4,700 to 5,500 calls (measured here from their reports).
- Report PANTA's numbers in their own column, as reported by the authors. They are context, not a head-to-head comparison. Do not claim that we beat or lose to PANTA.
- If the paper must claim that, or a reviewer asks, run PANTA with our model and our scoring. That is the more credible comparison and it costs much more.
- Do not install Defects4J or WSL. PANTA's repository already holds the 14 projects with their tests removed ([repository][repo]).

## PANTA: code, licence, provider

| Item | Finding |
| --- | --- |
| Code | [PANTA-TestAutomation/Panta][repo], commit `e8e0c67`, the replication package of the [ICSE 2026 paper](https://arxiv.org/abs/2503.13580) |
| Licence | Unclear. There is no LICENSE file; [pyproject.toml](https://github.com/PANTA-TestAutomation/Panta/blob/main/pyproject.toml) says "Apache 2.0". Ask the authors before redistributing any of it |
| OpenAI-compatible provider | Not as shipped. Model names come from a [fixed list](https://github.com/PANTA-TestAutomation/Panta/blob/main/src/panta/model_invocation/models.py). Calls go through LiteLLM, so a small patch should work (not tried) |
| Patch risk | [Cost is computed inside the retry loop](https://github.com/PANTA-TestAutomation/Panta/blob/main/src/panta/model_invocation/llm_invocation.py). From reading the code, a model that LiteLLM cannot price would be called 5 times and then fail |
| Windows | Not tried. It runs shell commands that use `grep`, and builds Tree-sitter grammars, which needs a C compiler |

## Classes and revisions

The 130 classes are published in [class_list.csv][list] (measured here: 130 unique rows, complexity 11 to 37). Revisions are in [d4j-fixed-version.csv](https://github.com/PANTA-TestAutomation/Panta/blob/main/evaluation/data/d4j-fixed-version.csv): all are fixed versions.

Cli-40f (2 classes), Codec-18f (7), Collections-28f (5), Compress-47f (9), Csv-16f (3), Gson-16f (4), JacksonCore-26f (9), JacksonDatabind-112f (9), JacksonXml-5f (4), Jsoup-93f (8), JxPath-22f (12), Lang-4f (17), Math-2f (30), Time-13f (11).

[IntTestGen](https://arxiv.org/abs/2605.26851) says it uses the 130 classes "identified by Gu et al.", which is this list. Its paper gives no artifact link. It says Defects4J v2.0.0; PANTA's paper says v2.0.1 and its setup script says v2.0.0.

## What Defects4J and the builds need

- [Defects4J](https://github.com/rjust/defects4j) now needs Java 11, Git, Subversion, Perl and `cpanm`. The 2.x versions needed Java 1.8.
- WSL is not installed here (measured: `wsl --list`).
- Building PANTA's copies with `mvn clean package`, JDK 17 and an empty Maven cache (measured here, one project at a time, other Java jobs running):

| Result | Projects | Seconds per project |
| --- | --- | ---: |
| Builds | 11 of 14: Cli, Codec, Collections, Csv, JacksonDatabind, JacksonXml, Jsoup, JxPath, Lang, Math, Time | 37 to 158; the first one (Cli) took 245 while filling the cache |
| Fails | Gson, JacksonCore: the `pom.xml` targets Java 6 | 22 to 78 |
| Fails | Compress: uses Pack200 | 63 |

All 14 took about 24 minutes of build time.

- JDK 17 causes all three failures. A portable JDK 11, the version IntTestGen used, should fix them (not tried).
- Still to set up for our arms: our prompt asks for JUnit 5 and these projects use [JUnit 3 and 4](https://github.com/PANTA-TestAutomation/Panta/blob/main/evaluation/data/d4j-fixed-version.csv). Our [compile](../benchmarks/compile-rate/README.md) and [effectiveness](../benchmarks/effectiveness/README.md) scripts already compile each test with JUnit 5 outside the project build, and measure coverage with JaCoCo and mutation with PIT. They need these 14 projects added (not tried).
- Our parser failed on `EntityArrays.java` in Lang-4f, which is not UTF-8 (measured here).

## Calls and tokens

| Run | Classes | Calls | Tokens |
| --- | ---: | ---: | ---: |
| PANTA, Llama 3.3 70B | 130 | 4,708 to 5,452 | 79.3 million |
| PANTA, sample | 30 | about 1,090 to 1,260 | about 18.3 million |
| Our two arms | 130 | 260 | at most 3.95 million |
| Our two arms, sample | 30 | 60 | at most 0.91 million |

**PANTA** (measured here from the authors' [reports][reports]): 1,363 iterations and at least 3,345 repair calls. The upper bound is 4 calls per iteration (1 generation and 3 repairs). Tokens are the sum of the token column. The 30-class row is 30/130 of the total, not a real sample. The reports' times add up to 53 minutes per class, the figure in the paper, which supports the reading. At [LiteLLM's Bedrock price](https://github.com/BerriAI/litellm/blob/v1.63.2-stable/model_prices_and_context_window.json) of $0.72 per million tokens, 130 classes cost about $57, and 116 hours if run one by one.

**Our arms**: calls = classes × arms × repeats × models. Tokens = input + calls × 4,096 (our output limit). Input was measured here by building the real prompts for all 130 classes (no context, and AST context with depth 2 and `max_dependencies` 30), counting 4 characters as one token:

| Arm | Mean input tokens per class | Median | Total |
| --- | ---: | ---: | ---: |
| No context | 8,507 | 5,865 | 1.11 million |
| AST context | 13,715 | 11,703 | 1.78 million |

121 of the 130 classes have at least one project dependency, so AST context can act on them. The full design in [plan-2027](plan-2027.md) (3 contexts × 3 models × 3 repeats) is 3,510 calls on 130 classes.

## Numbers that can be cited

All reported by the authors. Line, branch and mutation are percentages.

| Source and setup | Tool | Line | Branch | Mutation |
| --- | --- | ---: | ---: | ---: |
| [PANTA](https://arxiv.org/abs/2503.13580), Llama 3.3 70B | PANTA | 70.18 | 60.83 | 43.79 |
| PANTA, Claude 3.5 Haiku | PANTA | 73.20 | 66.52 | 47.92 |
| PANTA, Llama 3.3 70B | One prompt, no repair (their "baseline") | 32.69 | 24.87 | not reported |
| PANTA, Llama 3.3 70B | SymPrompt, reimplemented by them | 43.91 | 38.17 | 31.30 |
| [IntTestGen](https://arxiv.org/abs/2605.26851), Qwen3-Coder-30B | IntTestGen | 88.82 | 83.74 | 52.00 |
| IntTestGen, Qwen3-Coder-30B | PANTA | 68.83 | 58.84 | 38.33 |
| IntTestGen | EvoSuite 1.2.0 | 61.52 | 60.42 | 35.59 |

What differs, so these must not be mixed:

| | PANTA paper | IntTestGen paper | Ours |
| --- | --- | --- | --- |
| Model host | AWS Bedrock | local vLLM, 16k context | NVIDIA |
| Iterations | up to the class's highest complexity; stops after 3 without gain | 30; stops after 4 | 1 |
| Repairs per iteration | 3 | 5 | 0 |
| Average | over 130 classes | over 14 projects (measured here: it matches their table) | to decide |
| Tests that fail | dropped one by one | same for PANTA | a compile error fails the file; failing methods count for coverage, not for mutation |

- The one-prompt row is the closest to our setup: same model, one call per class, no repair. Its prompt still differs from both of ours.
- The average matters: PANTA's own Llama data gives 70.18 / 60.83 over classes and 71.75 / 61.34 over projects (measured here from [their results][cov]). Use the class average.
- PANTA publishes mutation per project, not per class.
- The two papers also disagree on cost. IntTestGen reports 5.74k tokens per method for PANTA; PANTA's Llama reports give about 26.7k (79.3 million over 2,971 methods).
- Llama 3.3 may have seen these projects in training.

## Our compile-rate projects

Only three of the 14 overlap with [summary.csv](../benchmarks/compile-rate/summary.csv). Versions come from each `pom.xml`.

| Project | Ours | PANTA's | Close enough? |
| --- | --- | --- | --- |
| commons-cli | 1.5.0 | 1.5-SNAPSHOT | Close, but 2 classes only |
| commons-collections4 | 4.5.0 | 4.2-SNAPSHOT | No |
| jsoup | 1.22.2-SNAPSHOT | 1.12.2-SNAPSHOT | No |

We have tests for classes with 14 of the 15 names, but their [compile rate](../benchmarks/compile-rate/README.md) and [coverage](../benchmarks/effectiveness/README.md) say nothing about PANTA: the versions and test framework differ, and our coverage counts only files that compile, from one attempt without repair.

## Other related work

| Work | Data | Use for us |
| --- | --- | --- |
| [MUTGEN](https://arxiv.org/abs/2506.02954) | HumanEval-Java and LeetCode-Java, single methods | None for project context |
| [AgoneTest, Classes2Test](https://arxiv.org/abs/2511.20403) ([data](https://github.com/lopsandrea/classes2test), no licence file) | 9,410 GitHub repositories | Too large; no PANTA numbers |
| [ASTER](https://arxiv.org/abs/2409.03093) | Commons CLI, Codec, Compress, JXPath and Java EE applications | Same project names, different setup |
| [IEEE Access, 10.1109/ACCESS.2025.3637221](https://doi.org/10.1109/ACCESS.2025.3637221) (Xplore 11269709) | HumanEval, per a search summary | Low. IEEE did not answer automated access, so the paper was not read |

[repo]: https://github.com/PANTA-TestAutomation/Panta
[list]: https://github.com/PANTA-TestAutomation/Panta/blob/main/evaluation/data/class_list.csv
[cov]: https://github.com/PANTA-TestAutomation/Panta/blob/main/evaluation/data/coverage_statistics.csv
[reports]: https://github.com/PANTA-TestAutomation/Panta/tree/main/result-files/control_llama3-3

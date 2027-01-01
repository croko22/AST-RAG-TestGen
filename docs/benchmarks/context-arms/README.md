# Context arms: `none`, `random` and `ast`

**Status: ready, not run.** No model was called. The paid run needs an approved model and budget.

**Do not mix new runs with the June 2026 results.** Those used an older prompt, which named an ice4j class and had a "Dependency Context" heading in every request. Both texts have changed, so compare only runs made with the same prompt.

| Arm | Prompt |
| --- | --- |
| `none` | The class under test, the list of its own public methods and the task |
| `random` | The same as `none`, plus declarations of unrelated types of the same project, as many and about as long as those of `ast` |
| `ast` (default) | The same as `none`, plus the declarations of the project types it uses |

```json
"matrix": {
  "providers": [{"name": "openrouter", "model": "meta-llama/llama-3.3-70b-instruct"}],
  "contexts": ["none", "ast"]
}
```

- Every class runs once per arm. The arms share the model, settings, output fixes and evaluator.
- The class's methods are under "Public Methods of the Class Under Test" in both arms. "Dependency Context" appears only when there are declarations from other project files. All adapters share this text.
- A manifest without `contexts` runs `ast`, with the same run IDs as before. A run ID does not depend on the prompt text, so use a new output folder for new runs.
- Each arm has its own run ID, so no run overwrites or reuses the output of the other.
- `context` is saved in every `result.json`, in `results.json` and in the config snapshot. Rankings and `thesis_metrics.csv` have one row per arm.
- `none` and `random` do not accept `repair_attempts`, because compiler errors quote signatures of other classes.

## Why `none` lists the public methods

The list is cut from the class itself, so it adds nothing from another file. Both arms start with the same text, and the only difference is the declarations. Without the list, a gain of `ast` could come from the list instead of the project context.

The `none` arm of [context-before-after](../context-before-after/README.md) has no list, so do not mix the results of the two.

## How `random` is drawn

- A type is **unrelated** when the class under test does not depend on it or name it, and it does not name the class.
- Each real declaration is replaced by a random one within 10% of its length. When there is none, the closest one is used, and the next draw makes up the difference.
- The draw depends on the class and the trial number, so it is repeatable and every trial sees other types.
- When `max_dependencies` hides some types, both arms print the same "more dependencies" line.
- A project without enough unrelated types raises an error.

**650 of the 702 classes with project dependencies get a random context within 10% of the real length** (limit 30, trial 1; the median ratio is 1.00):

| Project | Classes | Enough unrelated types | Within 10% |
| --- | ---: | ---: | ---: |
| commons-cli | 12 | 9 | 6 |
| commons-collections4 | 292 | 292 | 288 |
| ice4j | 146 | 146 | 145 |
| jsoup | 72 | 70 | 40 |
| morel | 113 | 113 | 106 |
| rtree | 67 | 67 | 65 |
| **Total** | **702** | **697** | **650** |

The losses are not random: most are in jsoup and in classes with more than 10 dependencies. [`random-balance.csv`](random-balance.csv) has every class, and [the protocol](../../research/context-experiment-protocol.md) says which ones can take part.

```bash
python scripts/check_random_context.py --workdir /tmp/compile-rate --output random-balance.csv
```

## What the paid run needs

A pilot with one reply per class and arm, as in the [2027 plan](../../research/plan-2027.md). The dry run gives:

| Arm | Classes | Calls | Input tokens | Largest input | Output tokens, at most |
| --- | ---: | ---: | ---: | ---: | ---: |
| `none` | 30 | 30 | 94,690 | 10,655 | 122,880 |
| `ast` | 30 | 30 | 274,510 | 24,918 | 122,880 |
| **Total** | **30** | **60** | **369,200** | | **245,760** |

- **Tokens are estimates:** characters divided by 4, because no tokenizer is installed. The limit is 4,096 output tokens per call.
- **Expected output:** about 69,000 tokens. The 830 test files saved in June average 1,144 tokens by the same rule.
- **Classes:** 5 from each of the six projects, drawn with seed 2027 from the 617 classes that use other project types and are not in the context-before-after sample.
- **Model and limit:** the manifests use the model of context-before-after and `max_dependencies` 30. Both are proposals. The benchmark does not fix the OpenRouter host, so set `OPENROUTER_PROVIDER_ORDER`.

Before paying:

1. Run it on Linux. The benchmark timeout does not work on Windows ([#10](https://github.com/croko22/AST-RAG-TestGen/issues/10)), so every run there ends as an error before the call.
2. Prepare the project copies with the command below. The evaluation commands do not work on the original projects.
3. Choose classes with dependencies. A class without them gets the same prompt in both arms, so the pair measures only chance. That is the case for **all 104 HumanEval-Java classes that MUTGEN used**, and for 3 of the 100 classes of context-before-after. The dry run counts them.

## Reproduce

It makes no model calls and needs no API key. `/tmp/compile-rate` is the folder that [`measure_compile_rate.py`](../compile-rate/README.md) creates, and it is only read.

```bash
REPO=$PWD
python -m benchmark.pilot_projects --source /tmp/compile-rate/src --output /tmp/pilot-projects
cd /tmp
for project in commons-cli commons-collections4 ice4j jsoup morel rtree; do
  python $REPO/main.py benchmark $REPO/docs/benchmarks/context-arms/manifests/$project.json \
    --dry-run --output /tmp/context-arms/$project
done
```

Each run folder gets `system_prompt.txt` and `user_prompt.txt`, the exact messages. `prompts.csv` lists every prompt with its hash and `estimate.json` has the totals. The [`prompts.csv`](prompts.csv) here joins the six projects. On Windows, set `PYTHONUTF8=1`.

## Evaluation commands

`benchmark.pilot_projects` copies the projects, because the original builds cannot evaluate a generated test. It changes only the build and the human test files:

- **Test libraries:** JUnit 5.10.2 and Mockito 5.11.0 in all six, as in the published compile rate. commons-cli and rtree had no JUnit 5, and only ice4j and rtree had Mockito.
- **PIT:** 1.17.0, limited to the class under test and its generated test. The evaluator fills `{class}` and `{test}` in `pit_cmd`.
- **JaCoCo:** 0.8.12, or the 0.8.14 that rtree already uses. commons-cli and rtree attach it in their own build, and a second agent breaks the tests. The fixed Surefire options of jsoup now keep the JaCoCo agent.
- **Human tests:** jsoup's `src/test/java11` and ice4j's test listener registration are removed. The evaluator leaves them in without the classes they need, so every generated test would fail.

Tests compile as Java 17, and the style and licence checks are off.

`scripts/check_evaluation.py` runs the real evaluator with these commands on one passing test per project. All six return every measure:

| Project | Class | Tests passed | Line % | Branch % | Mutants killed | Seconds |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| commons-cli | `OptionGroup` | 5 of 5 | 100.0 | 100.0 | 14 of 14 | 108 |
| commons-collections4 | `EditScript` | 7 of 7 | 100.0 | 100.0 | 6 of 6 | 109 |
| ice4j | `NetworkUtils` | 8 of 8 | 90.0 | 90.0 | 11 of 11 | 228 |
| jsoup | `Tag` | 25 of 25 | 84.3 | 47.7 | 54 of 71 | 99 |
| morel | `MapEntry` | 11 of 11 | 100.0 | 83.3 | 9 of 12 | 156 |
| rtree | `LineFloat` | 20 of 20 | 89.8 | 59.1 | 27 of 33 | 62 |

- commons-cli has no saved test that compiles, so [its test](evaluation-check/OptionGroupTest.java) is written by hand. The others are saved June tests.
- For those five, tests, coverage and mutants equal the results of `measure_effectiveness.py`, which does not use Maven to run them.
- The times are for one class, on Windows, two projects at a time, with other heavy work on the machine. The full rows are in [`evaluation-check.csv`](evaluation-check.csv).

```bash
python scripts/check_evaluation.py --workdir /tmp
```

## Checks

| Check | Result |
| --- | --- |
| `ast` prompt on `main` (`b89a2d0`) and on this branch, without the example name and the two headings, limit 30 | Equal for 100 of 100 classes of context-before-after |
| Same for the pilot, both arms, against the prompts before this change | Equal for 60 of 60 prompts |
| "Dependency Context" heading in the pilot prompts | 0 of 30 with `none`, 30 of 30 with `ast` |
| Benchmark package names in the instructions and examples, all adapters | None |
| The `ast` context starts with the full `none` context | 30 of 30 pilot classes |

## Compared with GENvanilla

[MUTGEN](https://arxiv.org/abs/2506.02954) (v8) gives its plain prompt as "Generate JUnit tests for the following method to achieve high branch and line coverage", followed by the code with its comments. It leaves out the system prompt and format rules. Its [repository](https://github.com/Amocy-Wang/MUTGEN) (`69dd37d`) has no separate template for GENvanilla, so **the full prompt could not be checked**. The repository values below are for its shared generator.

| | GENvanilla | `none` |
| --- | --- | --- |
| Code | A class with one target method | A whole class, often with many methods |
| Goal | High branch and line coverage | Tests that compile first, high branch coverage, business logic, edge cases |
| Extra text | None described in the paper | Nine rules, two example tests, list of public methods |
| Language | English | English, with Spanish examples and list title |
| Framework | JUnit 4 | JUnit 5 and Mockito |
| Reply | Repository: separate test functions in YAML, added to a test class | One complete test class |
| Model | Llama 3.3 70B, local, through Ollama | Set in the manifest |
| Temperature | 0.0 | 0.3 |
| Output limit | Repository: 4,096 tokens | 4,096 tokens |
| Runs | Average of three | `trials`, 1 by default |
| Fixing failed tests | The paper does not say if the baseline does it | No model repair; the package line is added if missing |

So `none` has the same role, a plain prompt without extra information, but it is not a copy of GENvanilla. Do not compare its scores directly with theirs.

## Limits

- The example tests name classes of the mock project (`UsuarioRepository`), which is not in the benchmark.
- The headings also change the `after` prompt of [context-before-after](../context-before-after/README.md). Its frozen hashes no longer match, so prepare that experiment again before running it.
- `ast` prompts are longer than `none`, so a gain over `none` could come from length. Compare with `random` to tell. The pilot manifests have only `none` and `ast`.

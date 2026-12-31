# Context arms: `none` and `ast`

**Status: ready, not run.** No model was called. The paid run needs an approved model and budget.

| Arm | Prompt |
| --- | --- |
| `none` | The class under test, the list of its own public methods and the task |
| `ast` (default) | The same, plus the declarations of the project types it uses |

```json
"matrix": {
  "providers": [{"name": "openrouter", "model": "meta-llama/llama-3.3-70b-instruct"}],
  "contexts": ["none", "ast"]
}
```

- Every class runs once per arm. The arms share the model, settings, output fixes and evaluator.
- A manifest without `contexts` runs `ast`, with the same prompts and run IDs as before.
- Each arm has its own run ID, so no run overwrites or reuses the output of the other.
- `context` is saved in every `result.json`, in `results.json` and in the config snapshot. Rankings and `thesis_metrics.csv` have one row per arm.
- `none` does not accept `repair_attempts`, because compiler errors quote signatures of other classes.

## Why `none` lists the public methods

The list is cut from the class itself, so it adds nothing from another file. Both arms start with the same text, and the only difference is the declarations. Without the list, a gain of `ast` could come from the list instead of the project context.

The `none` arm of [context-before-after](../context-before-after/README.md) has no list, so do not mix the results of the two.

## What the paid run needs

A pilot with one reply per class and arm, as in the [2027 plan](../../research/plan-2027.md). The dry run gives:

| Arm | Classes | Calls | Input tokens | Largest input | Output tokens, at most |
| --- | ---: | ---: | ---: | ---: | ---: |
| `none` | 30 | 30 | 94,495 | 10,649 | 122,880 |
| `ast` | 30 | 30 | 274,150 | 24,906 | 122,880 |
| **Total** | **30** | **60** | **368,645** | | **245,760** |

- **Tokens are estimates:** characters divided by 4, because no tokenizer is installed. The limit is 4,096 output tokens per call.
- **Expected output:** about 69,000 tokens. The 830 test files saved in June average 1,144 tokens by the same rule.
- **Classes:** 5 from each of the six projects, drawn with seed 2027 from the 617 classes that use other project types and are not in the context-before-after sample.
- **Model and limit:** the manifests use the model of context-before-after and `max_dependencies` 30. Both are proposals. The benchmark does not fix the OpenRouter host, so set `OPENROUTER_PROVIDER_ORDER`.

Before paying:

1. Set `timeout_seconds` and `retry_count` if the defaults (300 s, no retry) do not fit the provider. See [timeouts](../../architecture/benchmark-mode-hardening.md#timeouts-and-infrastructure-failures).
2. Check that the evaluation commands work in the six projects. They come from older manifests and were not tested here.
3. Choose classes with dependencies. A class without them gets the same prompt in both arms, so the pair measures only chance. That is the case for **all 104 HumanEval-Java classes that MUTGEN used**, and for 3 of the 100 classes of context-before-after. The dry run counts them.

## Reproduce

It makes no model calls and needs no API key. `/tmp/compile-rate` is the folder that [`measure_compile_rate.py`](../compile-rate/README.md) creates.

```bash
REPO=$PWD
cd /tmp
for project in commons-cli commons-collections4 ice4j jsoup morel rtree; do
  python $REPO/main.py benchmark $REPO/docs/benchmarks/context-arms/manifests/$project.json \
    --dry-run --output /tmp/context-arms/$project
done
```

Each run folder gets `system_prompt.txt` and `user_prompt.txt`, the exact messages. `prompts.csv` lists every prompt with its hash and `estimate.json` has the totals. The [`prompts.csv`](prompts.csv) here joins the six projects. On Windows, set `PYTHONUTF8=1`.

## Checks

| Check | Result |
| --- | --- |
| Full `ast` prompt on `main` (`b89a2d0`) and on this branch, limit 30 | Equal for 100 of 100 classes |
| Same, at the default limit of 10 | Equal for 30 of 30 classes |
| `ast` prompt equals the frozen `after` prompt of context-before-after | 100 of 100 |
| The `ast` context starts with the full `none` context | 234 of 234 classes |
| Names of other project types in the text around the class, `none` arm | One: `Request`, see below |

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

- **The system prompt names an ice4j class.** Its import rule uses `org.ice4j.message.Request` as the example, and ice4j is a benchmark project. Both arms have it, but for the ice4j classes `none` is not fully free of project information. The example tests also name classes of the mock project (`UsuarioRepository`). Changing them would change the prompt of existing manifests.
- **Every prompt has a "Dependency Context" heading.** With `none`, only the method list follows it. The heading is in the LLM adapters, and removing it for empty contexts would also change the `none` prompt of context-before-after.
- `ast` prompts are longer, so a gain could come from length. The `random` arm of [#14](https://github.com/croko22/AST-RAG-TestGen/issues/14) is needed to tell.
- `python main.py thesis-report` still pools all runs, so do not use it for a run with two arms.

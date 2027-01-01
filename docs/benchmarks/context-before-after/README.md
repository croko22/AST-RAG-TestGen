# Does the fixed context produce tests that compile?

**Status: ready to run, not run yet.** The prompts are frozen and the analysis below was written before any reply exists.

100 classes, one model, and one reply per class for each of three contexts:

| Arm | Project context in the prompt |
| --- | --- |
| `none` | None |
| `before` | As in the June 2026 runs: code at `e0adca7`, at most 10 dependencies |
| `after` | Current code, at most 30 dependencies |

The class source, instructions, model (Llama 3.3 70B Instruct), temperature (0.3) and output limit (4,096 tokens) are the same in all arms, and equal to the June settings.

**The service is not the one used in June.** NVIDIA retired the model: on 2026-12-25 it answered 410 to the first six calls, and no reply was saved. The run now uses OpenRouter with one fixed host, `coreweave/fp16`, because hosts serve the model at different precision. All arms use that host, so the comparison between them is not affected.

**Correction, 31 December 2026, before any reply existed:** the `before` arm was first frozen with a limit of 5. The June batches set no limit, so the default of 10 applied ([context coverage](../context-coverage/README.md)). The prompts were frozen again with 10, which changed 29 of the 100 `before` prompts. Two more hashes changed because of the system, as explained below. The sample and the other two arms did not change.

## Run it

You need git, Maven, a JDK and an API key in `.env` (`OPENROUTER_API_KEY`).

```bash
W=/tmp/compile-rate
python scripts/context_experiment.py prepare  --workdir $W            # no model calls
python scripts/context_experiment.py generate --workdir $W --limit 2  # trial: 6 calls
python scripts/context_experiment.py generate --workdir $W            # the other 294 calls
python scripts/context_experiment.py evaluate --workdir $W            # no model calls
```

- After `prepare`, `git diff` must show no change in `classes.csv`. That file has the hash of each prompt.
- The exception is the `before` hash of `Darn` and `TypeUnifier` in morel. The June parser gives several files the name `Nullable`, and the first file the system lists is used, so one package line can change. The published hashes come from Windows; another system can give different ones.
- `generate` can be stopped and repeated. It only asks for missing replies, and refuses to mix models, hosts, settings or instructions.
- `evaluate` writes no summary if a test could not be measured. Run it again in that case.
- The full run reads about 1.1 million tokens and writes at most 1.2 million.
- In June, projects averaged between 12 and 139 seconds per call. At that speed, four calls at a time need between 15 minutes and 3 hours.

## Analysis plan

**Main question:** does `after` compile more often than `before`, once the missing package line is added?

- **Every class counts.** A reply without Java is a failure. A call that the service never answers is repeated. If it never works, `--missing-as-failure` counts it as a failure, and the report must say how many there were.
- **Result:** the difference in percentage points, with a 95% bootstrap interval over classes and an exact McNemar test.
- **Improvement:** the interval is above 0. **No clear effect:** it includes 0. **Worse:** it is below 0.
- **Secondary:** `none` against `before` and `after`, and the same comparisons without adding the package line. These are exploratory, with no correction for multiple tests.

With 100 classes, the test detects an improvement of 15 points (20 classes gained, 5 lost) about 83% of the time. It detects one of 10 points (15 gained, 5 lost) about 54% of the time, so "no clear effect" would not rule out a small one.

## Sample

The 100 classes were drawn with seed 2027 from the 717 benchmark classes that use other types of their project. Projects contribute in proportion to their size, with at least 5 classes each. Do not reuse these classes in the main run.

## Rehearsal

The saved June tests of these 100 classes went through `evaluate` in place of the `before` replies. The status equals the [published one](../compile-rate/README.md) for 96 of them. The other 4 were syntax errors that became other compile errors, because Markdown fences are now removed. 19 compile as generated and 30 with the package line. These numbers are only a rough reference for `before`, since another service produced those tests.

## Limits

- It measures whether tests compile, not whether they pass or find bugs.
- `after` changes two things at once: the fixed context and the limit of 30.
- `after` prompts are about twice as long as `before`. This run cannot separate useful context from a longer prompt.
- One reply per class and one model. The result does not extend to other models.
- The classes come from the 829 saved June tests, so classes that failed to generate in June are not included.

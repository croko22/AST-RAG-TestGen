# Protocol: does relevant context help, or only a longer prompt?

**Status: draft, written before any model call.** It fixes the comparisons and the analysis of the main run ([#29](https://github.com/croko22/AST-RAG-TestGen/issues/29)). The model, the budget and the random arm ([#14](https://github.com/croko22/AST-RAG-TestGen/issues/14)) still need approval. After approval, commit this file unchanged, and report any later change as a deviation.

## Arms

| Arm | Prompt |
| --- | --- |
| `none` | The class under test, the list of its public methods and the task |
| `random` | The same, plus declarations of **unrelated** types of the same project |
| `ast` | The same, plus declarations of the project types that the class uses |

`random` copies the shape of `ast`: same heading, same number of types and about the same length. A type is unrelated when the class does not depend on it or name it, and it does not name the class. The draw depends on the class and the trial, so it is repeatable and each repeat uses a new draw.

Each reply is also scored after fixed repair rules: format, imports, and removal of the test methods that do not compile. This needs no extra calls.

## Questions and comparisons

| ID | Question | Comparison | Role |
| --- | --- | --- | --- |
| Q1 | Does relevant context help more than equally long unrelated context? | `ast` − `random`, without repair | Primary |
| Q2 | Does it still help after free repair? | `ast` − `random`, with repair | Primary |
| Q3 | Does a longer prompt help by itself? | `random` − `none` | Secondary |
| Q4 | What is the total effect of AST context? | `ast` − `none` | Secondary |

The two primary tests use Holm's correction. Secondary results are reported with intervals and without claims of significance.

## Outcomes

1. **Primary:** the reply gives a file in which at least one test compiles and passes, and no test fails. After repair, this applies to the tests that remain.
2. **Secondary:** the file compiles; share of written tests that compile and pass; line coverage, branch coverage and mutation score of the class under test.

Every planned attempt counts. Empty, cut or invalid replies are failures, and a failed attempt has zero coverage and mutation score. Provider errors are retried up to three times and are then reported as lost; they are not failures of the model.

Repair can reach a passing file by deleting tests. For this reason, the share of written tests is always reported next to the primary outcome.

## Sample

- **Classes:** 320 that use at least one other project type, drawn with a recorded seed and stratified by project.
- **Excluded before the draw:** classes of the pilot, and classes whose random context cannot be within 10% of the length of the real one.
  For trial 1, 650 of 702 classes qualify ([lengths](../benchmarks/context-arms/README.md#how-random-is-drawn)). Repeat the check for the three trials before the draw.
- **Cost of that exclusion:** jsoup keeps 40 of 72 classes, and classes with 30 or more dependencies 69 of 88. The results do not cover the classes that depend on most of their project.
- **Repeats:** three per class and arm, 2,880 calls per model.

Power for a paired difference with α = 0.05, when 45% of the attempts succeed and the real effect varies between classes with a standard deviation of 15 points:

| Correlation between repeats of a class | 0.3 | 0.5 | 0.7 |
| --- | ---: | ---: | ---: |
| Smallest difference with 80% power, 320 classes | 5.8 points | 5.1 points | 4.2 points |
| The same, for the stricter test of Holm's correction | 6.4 points | 5.6 points | 4.6 points |

These three assumptions are guesses. A simulation with correlation 0.5 gives 69% power for 5 points and 93% for 7 points, a little less than the formula. The pilot has one attempt per class and two arms, so it can correct the success rate but **not** the correlation between repeats.

## Analysis

- **Estimate:** difference in percentage points between two arms, averaged over repeats and then over classes.
- **Interval and test:** bootstrap of classes within projects, 10,000 samples.
- **Sensitivity:** logistic mixed model with random intercepts for class and project; results for each project; results without the largest project.
- **Equivalence:** a difference is "too small to matter" only if the whole 95% interval is within ±5 points. A non-significant result alone does not show that there is no effect.

## How the result will be read

| Result | Conclusion |
| --- | --- |
| Q1 and Q2 positive | Relevant context has an effect that free rules do not replace |
| Q1 positive, Q2 within ±5 points | Free rules replace the context |
| Q1 within ±5 points, Q3 positive | A longer prompt helps, its relevance does not |
| Q1 and Q3 within ±5 points | Context does not limit this model on these classes |
| An interval that crosses ±5 points | Not conclusive; report the interval |

## Threats

- **Memory of the projects:** the six projects are public and older than the model. Relevant declarations may already be known to the model, which reduces the effect. Add classes published after the model's cutoff and report them separately ([#15](https://github.com/croko22/AST-RAG-TestGen/issues/15)).
- **Unrelated is not harmless:** random declarations can distract the model, so `ast` − `random` can be larger than the benefit of relevance. Q3 shows it: a negative `random` − `none` means distraction.
- **Same project:** random types share the style and packages of the project, so Q1 measures the value of choosing the right types, not of seeing the project.
- **One model family** does not support claims about others.

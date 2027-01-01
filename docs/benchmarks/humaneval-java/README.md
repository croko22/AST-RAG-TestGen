# HumanEval-Java and LeetCode-Java

The two datasets of [MUTGEN](https://arxiv.org/abs/2506.02954) (v8), for comparison with its results. **They cannot show whether AST context helps:** every subject is one self-contained class.

## Prepare HumanEval-Java

Needs git, Maven and a JDK 11 or newer (17 was used). Run from the repository root:

```bash
python scripts/prepare_humaneval_java.py
```

It downloads [MUTGEN](https://github.com/Amocy-Wang/MUTGEN) at commit `69dd37d` into a new temporary folder, checks a SHA-256 of the files it reads, and builds them with Maven. It makes no model calls.

**Build result: 159 of 159 subjects compile** with `maven.compiler.release` 11. None fail. A failing subject would be moved to `failed/`, listed, and left out of the manifests, with exit code 1.

## Output

`datasets/humaneval-java/` (git-ignored; change it with `--output`):

| Path | Content |
| --- | --- |
| `subjects.csv` | One row per subject, see below |
| `src/main/java/original/<Class>.java` | Sources, renamed from `id_N.java` to the class name |
| `target/classes` | Compiled classes, class file version 55 (Java 11) |
| `pom.xml` | Written by the script: JUnit 5.10.2, JaCoCo 0.8.12, PIT 1.18.0 |
| `manifest.json`, `manifest-paper-104.json` | All subjects, and the 104 in MUTGEN's index |

`subjects.csv` columns: `id` (`id_0`), `class_name` (`original.HasCloseElements`), `source_file` and `classes_dir` (both relative to the output folder), `in_paper_index` (`yes`/`no`), `build` (`ok`/`failed`).

For EvoSuite, use `target/classes` as `-projectCP` and `class_name` as `-class`. All subjects share that folder.

## Run through the benchmark

[`campaigns/humaneval-java/manifest.json`](../../../campaigns/humaneval-java/manifest.json) lists all 159 subjects. Run from the repository root, because its `project_root` is relative. For the paper's subjects, use `datasets/humaneval-java/manifest-paper-104.json`.

The subject classes are package-private, so a test must declare `package original;`.

One hand-written test goes through the evaluator (compile, tests, JaCoCo, PIT):

```bash
python -m pytest tests/integration/test_humaneval_java_e2e.py -s --no-cov
```

On `id_0` it passed 2 of 2 tests, with 83.3% line and 100% branch coverage, and killed 8 of 10 mutants. One subject shows that the path works, nothing more. It took about two minutes on a Windows machine. Every evaluation rebuilds all 159 classes, and PIT mutates all of them before the report is filtered to the subject, so plan the time of a full run.

## The 104 subjects

The paper says it starts from 160 subjects and drops those where MUTGEN and EvoSuite both reach a 100% mutation score, leaving 104.

`index_humaneval_java.csv` in the artifact lists **104 unique ids, all with a source file**, and `autorun.sh` uses it to choose the subjects to run. So it is very likely the paper's set. Neither the paper nor the artifact's README says so, and the membership could not be checked: that needs MUTGEN and EvoSuite results per subject.

Mutant counts agree closely. The paper reports 1,144 mutants over its 104 subjects, 11 per subject. PIT 1.18.0 with default mutators, on this build, generates 1,167 over the 104 indexed subjects (11.2 each) and 411 over the other 55 (7.5 each). The counts are not identical, so this supports the set but does not prove it.

The artifact has 159 sources, not 160. Ids run from 0 to 163 without 31, 32, 38, 50 and 160.

Do not compare averages over all 159 subjects with the paper's 104-subject averages.

## Licence and contamination

| Dataset | Licence | Contamination |
| --- | --- | --- |
| HumanEval-Java (MUTGEN copy) | **No licence** in the repository. Do not redistribute the files. | High. See below. |
| LeetCode-Java (paper) | Unknown: the repositories are not named. | High. |
| Proposed LeetCode alternative | [CC BY-SA 4.0](https://github.com/doocs/leetcode/blob/main/LICENSE). Attribute, and share adaptations alike. | High. |

- **Origin.** The 161 entries in the artifact's `HumanEval_java_v1.jsonl` have the same ids, class names and method names as [`multilingual_humaneval`](https://github.com/amazon-science/mxeval) (repository licence Apache-2.0), which translates [HumanEval](https://github.com/openai/human-eval) (MIT). The prompts are not identical. These upstream licences do not give MUTGEN's files one.
- **HumanEval.** Public since 2021 and widely used to evaluate code models, including in Java translations. Llama 3.3 may have seen the problems, solutions and tests. This was not measured.
- **Comments give the answers.** 156 of the 159 sources have a Javadoc comment, typically with the specification and example outputs. The artifact's `src_withoutcomments` folder still has Javadoc in 79 files, so it is not comment-free. The script uses `src`, as the artifact's run scripts do.
- **LeetCode.** Problems and many solutions are public. Newer problems are less likely to be in the training data, but the draw below does not filter by date.

## LeetCode-Java

**The paper's 100 subjects cannot be recovered.** It searched GitHub for "Leetcode Java", took the top two "Best match" repositories, and did not name them. The artifact does not include them. Search ranking changes, so repeating the search does not repeat the sample.

**Recommendation:** sample from [doocs/leetcode](https://github.com/doocs/leetcode) at commit `0514d2fde7c40a85e8023ec333046a32bdb9c8b5`. It has a licence and a difficulty label per problem. At that commit, 1592 Medium and 681 Hard problems are free and have a `Solution.java`.

1. Shuffle each difficulty with seed 42.
2. Take problems in that order until 50 Medium and 50 Hard compile on Java 11.

[`leetcode-sample.csv`](leetcode-sample.csv) holds the first 50 draws of each. **None of them has been compiled.** To compile they need work that is not done yet:

- Every class is named `Solution`, so each needs its own package.
- Files have no imports, and types such as `ListNode` are only described in comments.

The paper also drops subjects where both tools reach 100%. Apply that after the EvoSuite run, taking the next draw for each one dropped. Results will not be directly comparable with the paper's LeetCode-Java numbers.

To rebuild the draw, save this as `draw.py`. `result.json` is `solution/result.json` at that commit. `java.txt` is `git ls-tree -r --name-only <commit> solution | grep '/Solution\.java$'`.

```python
# python draw.py result.json java.txt > leetcode-sample.csv
import json, random, sys, urllib.parse

index, files = sys.argv[1], sys.argv[2]
has_java = {line.rsplit("/", 1)[0] for line in open(files, encoding="utf-8")}
problems = json.load(open(index, encoding="utf-8"))
print("difficulty,draw,problem")
for level in ("Medium", "Hard"):
    pool = sorted(
        int(p["frontend_question_id"])
        for p in problems
        if p["difficulty_en"] == level
        and not p["paid_only"]
        and p["frontend_question_id"].isdigit()
        and urllib.parse.unquote(p["relative_path_en"]).strip("/").rsplit("/", 1)[0] in has_java
    )
    print(level, len(pool), file=sys.stderr)
    random.Random(42).shuffle(pool)
    for draw, number in enumerate(pool[:50], 1):
        print(f"{level},{draw},{number}")
```

# Results by model and prompt

Built by `scripts/build_results_table.py`. Do not edit it by hand.

The [README](README.md) has the rules. In brackets: tests behind the average.

## Compiling tests only

| Model | Prompt | Tests | Compile % | Branch % | Line % | Method % | Mutation % | Tests/file | AR | EH | EA | UT | MNT |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| meta/llama-3.3-70b-instruct | AST context | 829 | 23.6 | 62.8 (109) | 75.8 (161) | 78.4 (161) | 64.5 (139) | 9.34 (196) | 1.5 | 0.08 | 3.68 (195) | 0.54 | 1.29 |
| human | - | 281 | 100.0 | 74.8 (239) | 80.6 (275) | 81.3 (275) | 70.2 (270) | 11.59 (264) | 6.16 | 1.12 | 6.03 (263) | 0.43 | 3.13 |

## All saved tests, failures count as 0

| Model | Prompt | Tests | Compile % | Branch % | Line % | Method % | Mutation % | Tests/file | AR | EH | EA | UT | MNT |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| meta/llama-3.3-70b-instruct | AST context | 829 | 23.6 | 11.9 (576) | 16.3 (750) | 16.8 (750) | 12.4 (721) | 10.05 (768) | 1.72 | 0.55 | 3.67 (753) | 0.93 | 1.24 |
| human | - | 281 | 100.0 | 74.8 (239) | 80.6 (275) | 81.3 (275) | 70.2 (270) | 11.59 (264) | 6.16 | 1.12 | 6.03 (263) | 0.43 | 3.13 |

## All saved tests, classes with nothing to measure also count as 0

| Model | Prompt | Tests | Compile % | Branch % | Line % | Method % | Mutation % | Tests/file | AR | EH | EA | UT | MNT |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| meta/llama-3.3-70b-instruct | AST context | 829 | 23.6 | 8.3 (829) | 14.7 (829) | 15.2 (829) | 10.8 (829) | - | - | - | - | - | - |
| human | - | 281 | 100.0 | 63.6 (281) | 78.9 (281) | 79.5 (281) | 67.4 (281) | - | - | - | - | - | - |

## Same classes, compiling tests only

| Model | Prompt | Tests | Compile % | Branch % | Line % | Method % | Mutation % | Tests/file | AR | EH | EA | UT | MNT |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| meta/llama-3.3-70b-instruct | AST context | 70 | 100.0 | 64.1 (59) | 74.8 (69) | 79.4 (69) | 57.8 (62) | 11.18 (65) | 2.25 | 0.06 | 5.46 | 0.42 | 1.8 |
| human | classes of meta/llama-3.3-70b-instruct, AST context | 70 | 100.0 | 84.3 (59) | 81.6 (69) | 80.4 (69) | 73.3 (62) | 8.0 (65) | 4.57 | 0.49 | 4.15 | 0.35 | 2.22 |

## Same classes, failures count as 0

| Model | Prompt | Tests | Compile % | Branch % | Line % | Method % | Mutation % | Tests/file | AR | EH | EA | UT | MNT |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| meta/llama-3.3-70b-instruct | AST context | 281 | 24.9 | 15.8 (239) | 18.8 (275) | 19.9 (275) | 13.3 (270) | 12.79 (244) | 2.76 | 0.3 | 5.65 (243) | 0.93 | 1.7 |
| human | classes of meta/llama-3.3-70b-instruct, AST context | 281 | 100.0 | 74.8 (239) | 80.6 (275) | 81.3 (275) | 70.2 (270) | 8.89 (244) | 4.55 | 0.95 | 4.41 (243) | 0.4 | 2.18 |

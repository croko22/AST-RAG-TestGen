# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

- **Prompt change:** the class's own methods have their own heading, "Dependency Context" is printed
  only when there are dependency declarations, and the import example no longer names a benchmark
  project. Do not mix new runs with runs that used the older prompt
- Report each context arm separately in `thesis-report`
- Add `python -m benchmark.pilot_projects` and `scripts/check_evaluation.py`. The pilot manifests now
  measure coverage and mutation, checked with one test in each of the six projects
- Accept `{class}` and `{test}` in `pit_cmd`, so PIT can mutate only the class under test
- Add the `none` context arm as a plain-prompt baseline. `matrix.contexts` in the manifest selects
  `none` or `ast`; the arm is saved with every result and is never pooled with the other in rankings
- Make the benchmark dry run write the exact prompts and estimate calls and tokens. It needs no API
  key, JDK or Maven
- Evaluate generated tests through one path: `evaluate_test_file` in `benchmark/evaluator.py`
  serves both the benchmark runner and the MCP `coverage_suggestions` tool, which now reports
  line and branch coverage (or an explicit reason) instead of `null`; `postproc/validator.py`
  and the substring output classifier are removed
- Generate through one pipeline with injected collaborators: each file is parsed once, the
  prompt is assembled from the parsed class and its resolved dependencies, `RAGConfig` is the
  only RAG setting (built from the app config), and the unused metainfo/reftest flags are gone
- Write the full benchmark record from one module: `results.json` now includes `attempt_count`
  and `final_status`, and loading a saved run keeps `compile_errors`, `attempt_count` and
  `final_status` instead of resetting them
- Add `scripts/measure_compile_rate.py`: 196 of 829 saved tests compile (23.6%). The 98.0% reported
  before is the share of runs where the model returned a file
- Add `scripts/measure_context_coverage.py`, which shows how much project context reaches the prompt
- Add `scripts/measure_free_repair.py`, which repairs the saved tests with fixed rules and no model calls:
  format, missing imports, and removal of the test methods with errors
- Add `scripts/classify_compile_errors.py`, which checks whether the June 2026 prompt contained the
  declaration behind each remaining compile error. Nobody has checked its verdicts by hand yet
- Add `scripts/export_numbers.py`, which writes the published results as LaTeX commands and checks
  whether a document still has the current values
- Add the 2027 research plan
- Add `scripts/context_experiment.py`, which compares no context, the June 2026 context and the current one
- Use only the hosts in `OPENROUTER_PROVIDER_ORDER`, which was read and then ignored, and report
  OpenRouter calls that break midway as errors instead of saving the partial text
- Send recursively resolved dependencies to the model. They were computed and then ignored, so
  prompts only had direct dependencies. `max_depth` (default 2) is now separate from `max_dependencies`
- Include every project type a class uses: superclasses, interfaces, types used only in method bodies,
  enums, records, and classes behind static or nested imports. Coverage of used types went from 26.4%
  to 57.3% with the same limit of 5, and to 95.7% with a limit of 30
- Correct the context coverage of the June 2026 runs: 35.6% of the used types, not 26.4%. They used the
  default limit of 10 dependencies, and `scripts/measure_context_coverage.py` now uses it too
- Use that limit of 10 in the `before` arm of `scripts/context_experiment.py`, and freeze its prompts again.
  No reply existed yet
- Write dependencies as full declarations: constructors, `extends`/`implements`, `throws`, generics,
  arrays, varargs, enum constants, record components and nested types
- Fix the list of public methods the model is told to use, which was wrong for 344 of 811 classes
- Build the same prompt in every process: dependencies are ordered nearest first, then by source order
- Extract the Java code from replies with text around it, and report replies without Java as errors
- Declare the package of the class under test when the model leaves it out (`output_fixes` records it)
- Evaluate each generated test without the project's human tests, in the correct Maven module
- Fix JaCoCo parsing, which reported the first method's coverage instead of the total; coverage and
  mutation are now limited to the class under test
- Add the `environment_failure` and `no_tests_run` failure types
- Make `pyproject.toml` the only dependency list, add `uv.lock`, and remove `requirements.txt`
- Add an end-to-end smoke test with the real Java parser and Maven, run in CI
- Documentation overhaul: fix repository URLs, add CHANGELOG, CONTRIBUTING, and LICENSE files
- Add missing `NVIDIA_API_KEY` to `.env.template`
- Add Java 11+ JDK prerequisite to README and replication guide

## [0.1.0] - 2026-07-04

### Overview

Initial public release of AST-RAG TestGen, a Java unit test generator that combines
AST-based context retrieval, optional RAG semantic retrieval, and multi-provider LLM
generation. Developed as part of a thesis project benchmarking LLM-driven test generation
on the RefTest-12 dataset.

### Added

- **AST parsing pipeline** using Tree-sitter to extract package, imports, class/interface
  names, fields, and method signatures from Java source files
- **Dependency resolution** with depth-limited recursive resolution and class-to-file
  indexing (2026-03-23)
- **Multi-provider LLM client** with adapter pattern supporting Anthropic, OpenAI, GLM
  (Zhipu AI), Google Gemini, NVIDIA, and OpenRouter (2026-03-23)
- **Metainfo database** for preserving overloaded methods with canonical URIs (2026-03-24)
- **BundleExtractor** for test-to-focal-method mapping (2026-03-28)
- **Manifest-driven benchmark pipeline** for evaluating generated tests across projects
  and models (2026-03-31)
- **RefTest-12 dataset** gatherer and parser filtering (2026-04-03)
- **Rich terminal output**: progress bars, formatted tables, syntax highlighting for
  generated code (2026-04-14)
- **Modern CLI** powered by Typer with shell completion support (2026-04-14)
- **Modular architecture**: split monolithic codebase into focused modules — `core/`,
  `llm/`, `rag/`, `postproc/`, `mcp_server/`, `cli/`, `orchestration/` (2026-04-15)
- **Pre-commit hooks** with ruff linting and formatting (2026-04-19)
- **RAG pipeline**: AST-aware chunker, sentence-transformers embedder, ChromaDB vector
  indexer, and hybrid retriever blending vector similarity with AST relevance via
  alpha-weighted scoring (2026-04-21)
- **MCP server** for editor/IDE integration with `generate_tests`, `analyze_code`, and
  `coverage_suggestions` tools (2026-04-21)
- **Post-processing layer**: compilation validation, test execution, JaCoCo coverage
  parsing (line + branch), and heuristic quality scoring (2026-04-21)
- **PIT mutation testing** integration for benchmark evaluation (2026-04-24)
- **Few-shot examples** in system prompt to improve test generation quality (2026-04-26)
- **Feedback loop**: compile-error retry with corrected prompt (disabled by default)
  (2026-05-10)
- **Thesis report CLI command** for generating results packages (2026-05-12)
- **Multi-provider campaign manifests** for all six LLM providers (2026-05-14)
- **Seaborn visualization** with thesis-quality figures (7 plots) (2026-06-02)
- **Statistical analysis** with effect sizes and confidence intervals (2026-06-03)
- **RefTest-12 expansion**: added commons-cli, commons-collections4, ice4j, jsoup,
  morel, rtree, and additional projects — 12 projects total (2026-06-04 to 2026-06-10)
- **Replication guide** and self-contained `examples/` project for thesis review
  (2026-07-04)

### Changed

- Updated default NVIDIA model from deprecated `meta/llama-3.1-405b-instruct` to
  `meta/llama-3.3-70b-instruct`
- Consolidated subprocess execution behind a shared `CommandRunner` seam (2026-06-14)
- Deepened LLM adapters — moved shared prompt methods to `BaseLLMAdapter` (2026-06-14)
- Unified Java file scanning behind `JavaFileScanner` (2026-06-14)
- Extracted RAG pipeline into a dedicated deep module (2026-06-14)

### Fixed

- Handle `None` content from LLM adapters with generator safety check
- Use effective collection name in ChromaDB indexer queries to avoid collisions
- Remove phantom openapi-diff dependency and fix zero-latency entries in consolidated
  benchmark reports
- Fix import rule in prompt for fully qualified class names
- Stabilize benchmark evaluator semantics regardless of rich availability

### Infrastructure

- GitHub Actions CI with lint (ruff), type check (mypy), and test (pytest) stages
- Conda environment (`environment.yml`) and pip `pyproject.toml` with optional
  dependencies for RAG and MCP features
- Comprehensive test suite with unit, integration, and benchmark test markers
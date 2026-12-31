# Benchmark Mode Hardening (v1)

## Scope

This document captures the hardening behavior added for `benchmark-fidelity-hardening-v1`.

The changes are additive and keep legacy single-file mode unchanged.

## Preflight Policy (Fail vs Warn)

Benchmark mode now runs a manifest preflight pass before planning/execution.

- Hard fail (`severity=error`):
  - `MANIFEST_PATH_MISSING`
  - `MANIFEST_DATASET_FILE_MISSING`
  - `MANIFEST_PROVIDER_UNKNOWN`
  - `MANIFEST_PROVIDER_CREDENTIAL_MISSING`
  - `MANIFEST_TOOLCHAIN_MISSING`
- Warn-only (`severity=warning`):
  - `MANIFEST_EXPECTED_TEST_PARENT_MISSING`

If any `error` finding exists, benchmark mode exits with non-zero status and prints remediation hints.
Warnings are surfaced but do not block execution.

In a dry run, missing credentials and tools are only warnings, because nothing is called or compiled.

## Evaluation Isolation

A run measures only its generated test.

- The evaluation copy leaves out Java, Kotlin, Groovy and Scala files under `src/test/<language>`, including
  human helper classes, and every previous Maven `target` directory. Test resources are kept.
- The generated test is staged in the Maven module of its target class. Commands run from the
  project root, or from the module when the root has no `pom.xml`.
- A `-Dtest=...` list in `test_cmd` or `coverage_cmd` is replaced with the generated class.
- A run fails with `no_tests_run` if Maven succeeds without running the generated test.
- Before any LLM call, each project module must compile and run a trivial JUnit 5 test. If it
  cannot, its runs are recorded as `environment_failure` and left out of `success_rate`.

Limitation: projects that configure a non-standard test source directory are not stripped.

## Timeouts and Infrastructure Failures

No signals are used, so the limits work on Windows and Linux.

| What stops | Limit | Recorded as (`status` / `failure_type`) |
| --- | --- | --- |
| The model request | `run.timeout_seconds`, retried `run.retry_count` times | `timeout` / `environment_failure` |
| `compile_cmd` | 600 s | `error` / `environment_failure` |
| `test_cmd`, after `compile_cmd` passed | 600 s | `timeout` / `timeout` |
| `coverage_cmd` or `pit_cmd` | 600 s | The result stays, without that metric |

- A command that times out is stopped with all its child processes: a job object on Windows, a
  process group on Linux.
- `environment_failure` runs are left out of `success_rate` and `thesis_metrics.csv`. Provider
  errors and unexpected exceptions are recorded this way too. A reply without Java and a test that
  does not finish are failures of the model.
- With `compile_cmd` passing, a stalled `test_cmd` is blamed on the generated test.

Limits:

- `timeout_seconds` is the client's own request timeout. It limits each wait for the server, not
  the whole call, so a reply that keeps arriving slowly can take longer. A local server that sent
  one byte every 0.5 s was not cut off by a 1 s timeout.
- It does not cover parsing or dependency resolution.
- A provider may still charge for a request that the client gave up on.

## Coverage Fidelity Behavior

When the target is under `src/main/java`, coverage and mutation include only the target class and
its nested classes. The stdout fallback below applies only when the target class is unknown.

When `evaluation.coverage_cmd` is configured and compile/test succeed:

1. Prefer JaCoCo artifact parsing from `target/site/jacoco/jacoco.xml` (`LINE` counter).
2. If artifact is missing/unparsable, fallback to stdout regex extraction.
3. If no valid percentage in `[0, 100]` is found, set `coverage_pct = null` and persist reason.

Run-level coverage metadata persisted in outputs:

- `coverage_pct`
- `coverage_source` (`jacoco_xml`, `stdout_regex`, or `null`)
- `coverage_reason` (`coverage_unavailable` or `null`)

## Provenance Persistence

Reporter now emits a campaign-level `provenance.json` sidecar in the benchmark output root.

Each record includes:

- `repo_id`
- `repo_path`
- `resolved_commit`
- `branch`
- `dirty`
- `status` (`ok` or `unavailable`)
- `reason` (when unavailable)
- `captured_at`

`results.json` and `summary.json` also include:

- provenance artifact path
- provenance status counts

## Reporting Diagnostics

`summary.json` now includes campaign diagnostics:

- `preflight_warning_count`
- `coverage_fallback_count`
- `coverage_unavailable_count`

These diagnostics are also mirrored in `results.json` metadata.

## Acceptance Checklist (Spec Mapping)

- [x] Coverage extraction uses artifact-first strategy with fallback and null semantics.
- [x] Provenance artifact is emitted at campaign scope with non-blocking unavailable handling.
- [x] Manifest preflight enforces deterministic fail/warn policy before execution.
- [x] Evaluation config is threaded through batch execution path.
- [x] Campaign diagnostics surface preflight warnings and coverage fidelity counters.

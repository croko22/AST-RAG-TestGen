"""Tests for the benchmark dry run: exact prompts and a size estimate, no model."""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

import pytest

from benchmark.dry_run import write_dry_run
from benchmark.planner import plan_runs
from benchmark.schemas import BenchmarkManifest
from llm.client_new import LLMClient
from orchestration.benchmark import run_benchmark_mode

FIXTURE = Path(__file__).parent.parent / "fixtures" / "smoke_project"
TARGET = "src/main/java/com/example/smoke/PriceService.java"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    # Copied because JavaFileScanner ignores any path containing a "tests" directory.
    return Path(shutil.copytree(FIXTURE, tmp_path / "project"))


def _data(project_root="project", contexts=None, **run) -> dict:
    data = {
        "manifest_version": 1,
        "project_root": str(project_root),
        "dataset": [{"id": "svc", "java_file": TARGET}],
        "matrix": {"providers": [{"name": "nvidia", "model": "m"}]},
        "run": run,
        "evaluation": {"compile_cmd": "mvn test-compile", "test_cmd": "mvn test"},
    }
    if contexts is not None:
        data["matrix"]["contexts"] = contexts
    return data


def _manifest(*args, **kwargs) -> BenchmarkManifest:
    return BenchmarkManifest.model_validate(_data(*args, **kwargs))


def _write_manifest(tmp_path: Path, data: dict) -> Path:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def no_client(monkeypatch):
    def refuse(self, config=None):
        raise AssertionError("a dry run must not create a model client")

    monkeypatch.setattr(LLMClient, "__init__", refuse)


def test_dry_run_writes_the_full_prompt_of_each_arm(project, tmp_path, no_client):
    plans = plan_runs(_manifest(project, contexts=["none", "ast"]))

    write_dry_run(plans, tmp_path / "out")

    none, ast = [
        (tmp_path / "out" / plan.run_id / "user_prompt.txt").read_text(encoding="utf-8")
        for plan in plans
    ]
    source = (project / TARGET).read_text(encoding="utf-8")
    assert source in none and source in ast
    assert "taxFor(int amount);" in ast
    assert "taxFor(int amount);" not in none
    system = [(tmp_path / "out" / p.run_id / "system_prompt.txt").read_text() for p in plans]
    assert system[0] == system[1]
    assert "JUnit 5" in system[0]


def test_dry_run_estimates_calls_and_tokens_by_arm(project, tmp_path, no_client):
    plans = plan_runs(_manifest(project, contexts=["none", "ast"], trials=2))

    estimate = write_dry_run(plans, tmp_path / "out")

    with (tmp_path / "out" / "prompts.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 4
    for arm in ("none", "ast"):
        tokens = [int(row["input_tokens"]) for row in rows if row["context"] == arm]
        assert estimate["contexts"][arm] == {
            "calls": 2,
            "input_tokens": sum(tokens),
            "max_output_tokens": 2 * 4096,
        }
    assert estimate["total"]["calls"] == 4
    assert (
        estimate["contexts"]["ast"]["input_tokens"] > estimate["contexts"]["none"]["input_tokens"]
    )
    # Both trials of an arm send the same prompt.
    assert len({row["prompt_sha256"] for row in rows}) == 2
    saved = json.loads((tmp_path / "out" / "estimate.json").read_text(encoding="utf-8"))
    assert saved == estimate


def test_dry_run_counts_repair_calls_at_their_maximum(project, tmp_path, no_client):
    estimate = write_dry_run(plan_runs(_manifest(project, repair_attempts=2)), tmp_path / "out")

    assert estimate["total"]["calls"] == 3
    assert estimate["total"]["max_output_tokens"] == 3 * 4096


def test_dry_run_reports_classes_with_the_same_prompt_in_every_arm(project, tmp_path, no_client):
    data = _data(project, contexts=["none", "ast"])
    data["dataset"].append({"id": "alone", "java_file": TARGET.replace("Price", "Tax")})
    data["dataset"][1]["java_file"] = "src/main/java/com/example/smoke/TaxPolicy.java"

    estimate = write_dry_run(plan_runs(BenchmarkManifest.model_validate(data)), tmp_path / "out")

    assert estimate["same_prompt_in_all_contexts"] == ["alone"]


def test_benchmark_dry_run_needs_no_key_and_no_java(project, tmp_path, monkeypatch, no_client):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.setattr("benchmark.manifest.shutil.which", lambda tool: None)
    manifest = _write_manifest(tmp_path, _data(project, contexts=["none", "ast"]))

    assert run_benchmark_mode(str(manifest), str(tmp_path / "out"), dry_run=True) == 0

    assert (tmp_path / "out" / "estimate.json").exists()


def test_a_real_run_still_needs_the_key(project, tmp_path, monkeypatch, no_client):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    manifest = _write_manifest(tmp_path, _data(project))

    assert run_benchmark_mode(str(manifest), str(tmp_path / "out")) == 1

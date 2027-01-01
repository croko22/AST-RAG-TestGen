"""Write the prompts of a benchmark and estimate its size without calling a model."""

from __future__ import annotations

import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from benchmark.types import RunPlan

# There is no tokenizer here, so tokens are estimated from the text length.
CHARS_PER_TOKEN = 4


def write_dry_run(plans: list[RunPlan], output_dir: Path | str) -> dict[str, Any]:
    """Save the exact prompt of every run and return the estimated calls and tokens.

    Writes ``<run_id>/system_prompt.txt`` and ``<run_id>/user_prompt.txt``, an index in
    ``prompts.csv`` and the totals in ``estimate.json``. Repair attempts count as if all
    of them were used, without the compiler errors they add to the prompt.
    """
    from orchestration.generator import DEFAULT_LLM_MAX_TOKENS

    pipelines: dict[str, Any] = {}
    root = Path(output_dir)
    rows: list[dict[str, Any]] = []
    for plan in plans:
        system, user = prompt_messages(plan, pipelines)
        run_dir = root / plan.run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "system_prompt.txt").write_text(system, encoding="utf-8", newline="")
        (run_dir / "user_prompt.txt").write_text(user, encoding="utf-8", newline="")
        calls = 1 + plan.repair_attempts
        rows.append(
            {
                "run_id": plan.run_id,
                "dataset_id": plan.dataset_id,
                "provider": plan.provider,
                "model": plan.model,
                "trial": plan.trial,
                "context": plan.context,
                "calls": calls,
                "input_tokens": calls * ((len(system) + len(user)) // CHARS_PER_TOKEN),
                "max_output_tokens": calls * DEFAULT_LLM_MAX_TOKENS,
                "prompt_sha256": hashlib.sha256(f"{system}\0{user}".encode()).hexdigest(),
            }
        )

    with (root / "prompts.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    estimate = _estimate(rows)
    (root / "estimate.json").write_text(json.dumps(estimate, indent=2) + "\n", encoding="utf-8")
    return estimate


def prompt_messages(plan: RunPlan, pipelines: dict[str, Any]) -> tuple[str, str]:
    """Return the system and user messages a run will send, without calling a model.

    ``pipelines`` is shared by the runs of a project, because indexing it is the slow part.
    """
    from orchestration.generator import GenerationPipeline
    from rag.retriever import DependencyResolver, JavaFileRetriever

    if plan.project_root not in pipelines:
        resolver = DependencyResolver(JavaFileRetriever(plan.project_root))
        pipelines[plan.project_root] = GenerationPipeline(resolver=resolver)
    prompt = pipelines[plan.project_root].prepare_prompt(
        str(Path(plan.project_root) / plan.java_file),
        plan.project_root,
        max_dependencies=plan.max_dependencies,
        context=plan.context,
    )
    return _messages(plan.provider, prompt.code_under_test, prompt.dependency_context)


def format_estimate(estimate: dict[str, Any]) -> str:
    """Describe an estimate in a few lines for the terminal."""
    lines = [
        f"    {name}: {part['calls']} calls, about {part['input_tokens']:,} input tokens, "
        f"at most {part['max_output_tokens']:,} output tokens"
        for name, part in [*estimate["contexts"].items(), ("total", estimate["total"])]
    ]
    same = estimate["same_prompt_in_all_contexts"]
    if same:
        lines.append(f"    Same prompt in every context: {len(same)} classes")
    return "\n".join(lines)


def _messages(provider: str, code: str, context: str) -> tuple[str, str]:
    """Build both messages with the adapter that would send them."""
    from llm.client_new import LLMClient

    adapter_class = LLMClient._ADAPTER_MAP[provider.lower()]
    # Skips __init__, which creates the client of the provider. The prompts do not use it.
    adapter = adapter_class.__new__(adapter_class)
    return adapter.build_system_prompt(), adapter.build_user_prompt(code, context)


def _estimate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_context: dict[str, list[dict[str, Any]]] = defaultdict(list)
    prompts: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for row in rows:
        by_context[row["context"]].append(row)
        prompts[row["dataset_id"]][row["context"]].add(row["prompt_sha256"])
    return {
        "chars_per_token": CHARS_PER_TOKEN,
        "contexts": {context: _totals(group) for context, group in by_context.items()},
        "total": _totals(rows),
        "same_prompt_in_all_contexts": [
            dataset_id
            for dataset_id, arms in prompts.items()
            if len(arms) > 1 and len({frozenset(hashes) for hashes in arms.values()}) == 1
        ],
    }


def _totals(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {
        field: sum(row[field] for row in rows)
        for field in ("calls", "input_tokens", "max_output_tokens")
    }

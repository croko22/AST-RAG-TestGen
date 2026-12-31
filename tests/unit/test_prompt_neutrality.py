"""The instructions sent with every class must not mention a benchmark project."""

from __future__ import annotations

import json
import re
from functools import cache
from itertools import takewhile
from pathlib import Path

import pytest

from llm.client_new import LLMClient

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCES = "src/main/java/"
DOTTED_NAME = re.compile(r"[A-Za-z_]\w*(?:\.\w+)+")


@cache
def _benchmark_packages() -> dict[str, str]:
    """Return the root package of every project named in a benchmark manifest."""
    packages: dict[str, list[list[str]]] = {}
    folders = (REPO_ROOT / "campaigns", REPO_ROOT / "docs" / "benchmarks")
    for path in sorted(path for folder in folders for path in folder.rglob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "dataset" not in data:
            continue
        for entry in data["dataset"]:
            _, found, source = entry["java_file"].replace("\\", "/").rpartition(SOURCES)
            if found:
                package = source.split("/")[:-1]
                # Two segments can be shared by unrelated projects, such as com.github.
                packages.setdefault(".".join(package[:3]), []).append(package)
    return {name: _shared_package(found) for name, found in packages.items()}


def _shared_package(packages: list[list[str]]) -> str:
    shared = takewhile(lambda parts: len(set(parts)) == 1, zip(*packages, strict=False))
    return ".".join(parts[0] for parts in shared)


def test_the_benchmark_packages_are_found():
    assert set(_benchmark_packages().values()) >= {
        "org.ice4j",
        "org.jsoup",
        "net.hydromatic.morel",
        "com.github.davidmoten.rtree",
    }


@pytest.mark.parametrize("provider", sorted(LLMClient._ADAPTER_MAP))
def test_instructions_and_examples_name_no_benchmark_package(provider):
    adapter_class = LLMClient._ADAPTER_MAP[provider]
    adapter = adapter_class.__new__(adapter_class)
    text = adapter.build_system_prompt() + adapter.build_user_prompt("", "")

    names = DOTTED_NAME.findall(text)
    leaked = [
        name
        for name in names
        for package in _benchmark_packages().values()
        if name == package or name.startswith(f"{package}.")
    ]

    assert "fully qualified names (e.g., " in text
    assert leaked == []

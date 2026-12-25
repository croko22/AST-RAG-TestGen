"""Measure how much project context really reaches the prompt.

For every class that has a saved generated test, this script builds the prompt
context with ``PromptBuilder`` and checks which project types used by the class
appear in it with their signatures. It makes no LLM calls.

Type use is approximated by name: a capitalized identifier in the source, outside
comments, that matches a main source file of the same project.

Usage (after ``measure_compile_rate.py``, which clones the projects):
    PYTHONHASHSEED=0 python scripts/measure_context_coverage.py --workdir /tmp/compile-rate

``PYTHONHASHSEED`` is fixed because ``PromptBuilder`` truncates an unordered set,
so the selected dependencies change slightly between processes.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import io
import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.prompt_builder import PromptBuilder
from rag.retriever import DependencyResolver, JavaFileRetriever

PER_TEST_CSV = REPO_ROOT / "docs" / "benchmarks" / "compile-rate" / "per-test.csv"
OUTPUT_CSV = REPO_ROOT / "docs" / "benchmarks" / "context-coverage" / "summary.csv"
# Value used in the published benchmark runs.
MAX_DEPENDENCIES = 5
FIELDS = [
    "classes",
    "classes_using_project_types",
    "classes_with_no_context",
    "same_package_types",
    "same_package_in_prompt",
    "other_package_types",
    "other_package_in_prompt",
    "classes_without_source",
]


def package_of(source: str) -> str:
    """Return the declared package, or an empty string."""
    match = re.search(r"^\s*package\s+([\w.]+)", source, re.MULTILINE)
    return match.group(1) if match else ""


def used_types(source: str, project_types: set[str]) -> set[str]:
    """Return the project types named in ``source`` outside comments."""
    code = re.sub(r"/\*.*?\*/|//[^\n]*", "", source, flags=re.DOTALL)
    return set(re.findall(r"\b[A-Z]\w*", code)) & project_types


def types_in_context(context: str) -> set[str]:
    """Return the types whose signatures ``PromptBuilder`` included."""
    return set(re.findall(r"^public (?:class|interface) (\w+)", context, re.MULTILINE))


def measure_project(source_root: Path, class_names: set[str]) -> Counter:
    """Count used and delivered types for the given classes of one project."""
    if not source_root.is_dir():
        raise SystemExit(f"Missing {source_root}. Run scripts/measure_compile_rate.py first.")
    files: dict[str, Path] = {}
    for path in sorted(source_root.rglob("*.java")):
        if "/src/test/" not in path.as_posix():
            files.setdefault(path.stem, path)
    sources = {name: path.read_text(errors="ignore") for name, path in files.items()}
    counts: Counter = Counter(classes_without_source=len(class_names - files.keys()))
    with contextlib.redirect_stdout(io.StringIO()):
        retriever = JavaFileRetriever(str(source_root))
        builder = PromptBuilder(retriever, DependencyResolver(retriever))
        for name in sorted(class_names & files.keys()):
            _, context = builder.build_prompt(str(files[name]), max_dependencies=MAX_DEPENDENCIES)
            delivered = types_in_context(context)
            used = used_types(sources[name], files.keys() - {name})
            counts["classes"] += 1
            counts["classes_using_project_types"] += bool(used)
            counts["classes_with_no_context"] += bool(used) and not used & delivered
            for other in used:
                same = package_of(sources[other]) == package_of(sources[name])
                group = "same_package" if same else "other_package"
                counts[f"{group}_types"] += 1
                counts[f"{group}_in_prompt"] += other in delivered
    return counts


def main() -> None:
    """Measure every project and write the summary CSV."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=OUTPUT_CSV)
    parser.add_argument(
        "--tests",
        type=Path,
        default=PER_TEST_CSV,
        help="per-test.csv from measure_compile_rate.py, which lists the classes to check.",
    )
    args = parser.parse_args()

    classes: dict[str, set[str]] = {}
    saved_tests = 0
    with args.tests.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            name = Path(row["test"]).stem.removesuffix("Test")
            classes.setdefault(row["project"], set()).add(name)
            saved_tests += 1

    roots = [args.workdir / "src" / project for project in classes]
    with ProcessPoolExecutor() as pool:
        results = list(pool.map(measure_project, roots, classes.values()))
    rows = [*zip(classes, results, strict=True), ("TOTAL", sum(results, Counter()))]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["project", *FIELDS])
        for project, counts in rows:
            writer.writerow([project, *(counts[field] for field in FIELDS)])
            print(project, *(counts[field] for field in FIELDS), sep="\t")
    total = rows[-1][1]
    print(
        f"{saved_tests} saved tests cover {sum(map(len, classes.values()))} distinct classes; "
        f"{total['classes_without_source']} have no matching source file and were skipped."
    )


if __name__ == "__main__":
    main()

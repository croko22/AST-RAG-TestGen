"""Measure how much project context really reaches the prompt.

For every class that has a saved generated test, this script builds the prompt
context with ``PromptBuilder`` and checks which project types used by the class
appear in it with their signatures. It makes no LLM calls.

Type use is approximated by name: a capitalized identifier in the source, outside
comments, that matches a main source file of the same project. Words in strings and
library or nested classes with the same name are therefore counted as used too.

Usage (after ``measure_compile_rate.py``, which clones the projects):
    python scripts/measure_context_coverage.py --workdir /tmp/compile-rate \\
        --max-dependencies 10 --output /tmp/summary.csv --types-output /tmp/types.csv

A used type that is missing from the prompt is either ``over_limit`` (resolved, but
dropped by ``--max-dependencies``) or ``not_resolved``.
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

from core.prompt_builder import DEFAULT_MAX_DEPTH, PromptBuilder
from rag.retriever import DependencyResolver, JavaFileRetriever

PER_TEST_CSV = REPO_ROOT / "docs" / "benchmarks" / "compile-rate" / "per-test.csv"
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
    "over_limit",
    "not_resolved",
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


def measure_project(
    source_root: Path, class_names: set[str], max_dependencies: int
) -> tuple[Counter, list[tuple[str, str, str]]]:
    """Count used and delivered types, and list ``(class, type, status)`` for each use."""
    if not source_root.is_dir():
        raise SystemExit(f"Missing {source_root}. Run scripts/measure_compile_rate.py first.")
    files: dict[str, Path] = {}
    for path in sorted(source_root.rglob("*.java")):
        if "/src/test/" not in path.as_posix():
            files.setdefault(path.stem, path)
    sources = {name: path.read_text(errors="ignore") for name, path in files.items()}
    types: list[tuple[str, str, str]] = []
    counts: Counter = Counter(classes_without_source=len(class_names - files.keys()))
    with contextlib.redirect_stdout(io.StringIO()):
        retriever = JavaFileRetriever(str(source_root))
        resolver = DependencyResolver(retriever)
        builder = PromptBuilder(retriever, resolver)
        for name in sorted(class_names & files.keys()):
            parsed = retriever.parse_file(str(files[name]))
            dependencies = resolver.resolve_class_dependencies(parsed, DEFAULT_MAX_DEPTH)
            _, context = builder.build_prompt(
                str(files[name]), max_dependencies=max_dependencies, dependencies=dependencies
            )
            delivered = types_in_context(context)
            resolved = {dependency.name for dependency in dependencies}
            used = used_types(sources[name], files.keys() - {name})
            counts["classes"] += 1
            counts["classes_using_project_types"] += bool(used)
            counts["classes_with_no_context"] += bool(used) and not used & delivered
            for other in sorted(used):
                same = package_of(sources[other]) == package_of(sources[name])
                group = "same_package" if same else "other_package"
                counts[f"{group}_types"] += 1
                if other in delivered:
                    status = "in_prompt"
                    counts[f"{group}_in_prompt"] += 1
                else:
                    status = "over_limit" if other in resolved else "not_resolved"
                    counts[status] += 1
                types.append((name, other, status))
    return counts, types


def write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    """Write one CSV file, creating its directory when needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def main() -> None:
    """Measure every project and write the summary CSV."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", maxsplit=1)[0])
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--tests",
        type=Path,
        default=PER_TEST_CSV,
        help="per-test.csv from measure_compile_rate.py, which lists the classes to check.",
    )
    parser.add_argument(
        "--max-dependencies",
        type=int,
        default=MAX_DEPENDENCIES,
        help="Dependencies allowed in each prompt (default: the published runs' value).",
    )
    parser.add_argument(
        "--types-output",
        type=Path,
        help="Also write every used type with its status to this CSV file.",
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
        limits = [args.max_dependencies] * len(roots)
        results = list(pool.map(measure_project, roots, classes.values(), limits))
    projects = [counts for counts, _ in results]
    rows = [*zip(classes, projects, strict=True), ("TOTAL", sum(projects, Counter()))]

    table = [[project, *(counts[field] for field in FIELDS)] for project, counts in rows]
    write_csv(args.output, ["project", *FIELDS], table)
    for row in table:
        print(*row, sep="\t")
    if args.types_output:
        uses = [
            [project, *use]
            for project, (_, types) in zip(classes, results, strict=True)
            for use in types
        ]
        write_csv(args.types_output, ["project", "class", "type", "status"], uses)
    total = rows[-1][1]
    print(
        f"{saved_tests} saved tests cover {sum(map(len, classes.values()))} distinct classes; "
        f"{total['classes_without_source']} have no matching source file and were skipped."
    )


if __name__ == "__main__":
    main()

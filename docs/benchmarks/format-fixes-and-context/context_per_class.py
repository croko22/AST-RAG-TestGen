"""List, for each class, how many of its project types reached the June prompt.

It applies the published method of ``scripts/measure_context_coverage.py`` at
commit e0adca7, but writes one row per class instead of totals. No model calls.

Usage (PYTHONHASHSEED=0 PYTHONUTF8=1):
  python context_per_class.py --code <checkout of e0adca7> --workdir <compile-rate workdir>
      --output context-per-class.csv [--max-dependencies 10]

Use the code at e0adca7 (the June pipeline), not a later commit: newer retrievers
deliver the project types this measurement is meant to audit. The evaluated June
batches passed no dependency limit, so the CLI default of 10 applied.
"""

import argparse
import contextlib
import csv
import io
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path


def measure(code: str, root: str, names: list[str], max_dependencies: int) -> list[dict]:
    sys.path[:0] = [code, str(Path(code) / "scripts")]
    import measure_context_coverage as mcc

    files: dict[str, Path] = {}
    for path in sorted(Path(root).rglob("*.java")):
        if "/src/test/" not in path.as_posix():
            files.setdefault(path.stem, path)
    sources = {name: path.read_text("utf-8", errors="ignore") for name, path in files.items()}
    rows = []
    with contextlib.redirect_stdout(io.StringIO()):
        retriever = mcc.JavaFileRetriever(root)
        builder = mcc.PromptBuilder(retriever, mcc.DependencyResolver(retriever))
        for name in sorted(set(names) & files.keys()):
            _, context = builder.build_prompt(str(files[name]), max_dependencies=max_dependencies)
            delivered = mcc.types_in_context(context)
            used = mcc.used_types(sources[name], files.keys() - {name})
            package = mcc.package_of(sources[name])
            same = {t for t in used if mcc.package_of(sources[t]) == package}
            rows.append(
                {
                    "project": Path(root).name,
                    "class": name,
                    "loc": sum(bool(line.strip()) for line in sources[name].splitlines()),
                    "same": len(same),
                    "same_in_prompt": len(same & delivered),
                    "other": len(used - same),
                    "other_in_prompt": len((used - same) & delivered),
                }
            )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code", type=Path, required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--max-dependencies", type=int, default=10)
    args = parser.parse_args()
    classes: dict[str, list[str]] = {}
    per_test = args.code / "docs/benchmarks/compile-rate/per-test.csv"
    with per_test.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            name = Path(row["test"]).stem.removesuffix("Test")
            classes.setdefault(row["project"], []).append(name)
    code = str(args.code.resolve())
    with ProcessPoolExecutor(6) as pool:
        jobs = [
            pool.submit(
                measure,
                code,
                str(args.workdir.resolve() / "src" / project),
                names,
                args.max_dependencies,
            )
            for project, names in classes.items()
        ]
        rows = [row for job in jobs for row in job.result()]
    with args.output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    total = {
        key: sum(row[key] for row in rows) for key in rows[0] if key not in ("project", "class")
    }
    print(len(rows), "classes", total)


if __name__ == "__main__":
    main()

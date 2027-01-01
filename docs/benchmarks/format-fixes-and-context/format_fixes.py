"""Recompile the saved tests after automatic format fixes. No model calls.

Variants, each compiled alone:
  as_generated  the saved file, to check that this method gives the published status
  package       the package line of the class under test is added when missing
  package_code  the same, after removing Markdown fences and surrounding text

Usage (after ``scripts/measure_compile_rate.py``, whose workdir is only read):
  python format_fixes.py --repo <AST-RAG-TestGen> --workdir <compile-rate workdir>
      --output format-fixes.csv
"""

import argparse
import csv
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

VARIANTS = ["as_generated", "package", "package_code"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.path[:0] = [str(args.repo), str(args.repo / "scripts")]
    import measure_compile_rate as mcr

    from core.java_output import GenerationError, ensure_package, extract_java_code

    work = args.workdir.resolve()
    published_csv = args.repo / "docs/benchmarks/compile-rate/per-test.csv"
    with published_csv.open(encoding="utf-8") as handle:
        published = list(csv.DictReader(handle))

    # Same rule as measure_context_coverage.py: the main source with the same name.
    packages: dict[tuple[str, str], str] = {}
    for project in mcr.PROJECTS:
        for path in sorted((work / "src" / project).rglob("*.java")):
            if "/src/test/" not in path.as_posix() and (project, path.stem) not in packages:
                code = path.read_text("utf-8", errors="ignore")
                match = re.search(r"^\s*package\s+([\w.]+)", code, re.MULTILINE)
                packages[project, path.stem] = match.group(1) if match else ""

    libraries = (work / "test-libraries/compile-rate.classpath").read_text("utf-8").strip()
    with tempfile.TemporaryDirectory(prefix="format_fixes_") as folder:
        root = Path(folder)
        for project in mcr.PROJECTS:
            source = work / "src" / project
            own = (source / "compile-rate.classpath").read_text("utf-8").strip()
            parts = [str(source / "target" / "classes"), own, libraries]
            (root / f"{project}.cp").write_text(os.pathsep.join(filter(None, parts)), "utf-8")
        lines, rows = [], []
        for index, row in enumerate(published):
            original = (args.repo / row["test"]).read_text(encoding="utf-8")
            name = Path(row["test"]).name
            package = packages.get((row["project"], name.removesuffix("Test.java")), "")
            with_package = ensure_package(original, package)
            try:
                clean = ensure_package(extract_java_code(original), package)
            except GenerationError:
                clean = with_package
            rows.append(
                {
                    "project": row["project"],
                    "test": row["test"],
                    "published": row["status"],
                    "package_added": int(with_package != original),
                    "source_found": int(bool(package)),
                }
            )
            seen: dict[str, str] = {}
            for variant, code in zip(VARIANTS, (original, with_package, clean), strict=True):
                if code in seen:  # Same text, same result: compile it once.
                    rows[index][variant] = seen[code]
                    continue
                seen[code] = variant
                target = root / f"{index}-{variant}.java"
                target.write_text(code, encoding="utf-8")
                cp = root / f"{row['project']}.cp"
                lines.append(f"{index} {variant}\t{cp}\t{name}\t{target}")
        (root / "list.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        java = ["java", "-XX:ActiveProcessorCount=1", "-Dfile.encoding=UTF-8", "-Xmx2g"]
        java += [str(Path(__file__).with_name("CompileAll.java")), str(root / "list.tsv")]
        raw = root / "raw.tsv"
        with raw.open("w", encoding="utf-8") as handle:
            subprocess.run(java, stdout=handle, check=True)
        results = {}
        for line in raw.read_text("utf-8").splitlines():
            key, first, _ = line.split("\t")
            index, variant = key.split(" ")
            results[int(index), variant] = first
    for index, row in enumerate(rows):
        for variant in VARIANTS:
            first = results[index, row.get(variant, variant)]
            row[f"{variant}_error"] = first
        for variant in VARIANTS:
            row[variant] = mcr.classify(row[f"{variant}_error"])
    mcr.write_csv(args.output, rows)
    same = sum(row["published"] == row["as_generated"] for row in rows)
    print(f"as_generated equals the published status in {same} of {len(rows)}")
    for column in ["published", *VARIANTS]:
        print(column, dict(Counter(row[column] for row in rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

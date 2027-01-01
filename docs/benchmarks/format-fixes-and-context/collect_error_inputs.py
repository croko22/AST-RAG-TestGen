"""Write the three inputs of ``error_causes.py``. No model calls.

  compile-errors.csv   every distinct error of each saved test after both format fixes
  delivered-types.csv  project types in the rebuilt June prompt of each class (limit of 10)
  project-types.csv    every named type that the project compiles, with its package

Usage (PYTHONHASHSEED=0 PYTHONUTF8=1), after ``scripts/measure_compile_rate.py``:
  python collect_error_inputs.py --repo <AST-RAG-TestGen> --code <checkout of e0adca7>
      --workdir <compile-rate workdir> --output <folder> [--jobs 2]
"""

import argparse
import contextlib
import csv
import io
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX_DEPENDENCIES = 10  # Default of the command that generated the June batches.


def main_sources(root: Path) -> dict[str, Path]:
    """Main source files by name; the first path wins, as in the other scripts."""
    files: dict[str, Path] = {}
    for path in sorted(root.rglob("*.java")):
        if "/src/test/" not in path.as_posix():
            files.setdefault(path.stem, path)
    return files


def compiled_types(classes: Path) -> list[tuple[str, str]]:
    """Package and name (``Outer.Inner``) of every named type below ``target/classes``."""
    found = set()
    for path in classes.rglob("*.class"):
        package, name = path.relative_to(classes).parent.parts, path.stem
        if package[:1] != ("META-INF",) and name not in ("module-info", "package-info"):
            if not re.search(r"\$\d|\$$", name):
                found.add((".".join(package), name.replace("$", ".")))
    return sorted(found)


def delivered(code: str, root: str, names: list[str]) -> list[dict]:
    """List the project types in the prompt of each class, built with the June code."""
    sys.path[:0] = [code, str(Path(code) / "scripts")]
    import measure_context_coverage as mcc

    files, rows = main_sources(Path(root)), []
    with contextlib.redirect_stdout(io.StringIO()):
        retriever = mcc.JavaFileRetriever(root)
        builder = mcc.PromptBuilder(retriever, mcc.DependencyResolver(retriever))
        for name in sorted(set(names) & files.keys()):
            _, context = builder.build_prompt(str(files[name]), max_dependencies=MAX_DEPENDENCIES)
            types = " ".join(sorted(mcc.types_in_context(context)))
            rows.append({"project": Path(root).name, "class": name, "types_in_prompt": types})
    return rows


def compile_errors(repo: Path, work: Path, tests: list[dict], files: dict, jobs: int) -> list[dict]:
    """Compile each test alone after both format fixes and list its distinct errors."""
    sys.path[:0] = [str(repo)]
    from core.java_output import GenerationError, ensure_package, extract_java_code

    libraries = (work / "test-libraries/compile-rate.classpath").read_text("utf-8").strip()
    with tempfile.TemporaryDirectory(prefix="error_causes_") as folder:
        root, lines = Path(folder), []
        for project in files:
            source = work / "src" / project
            own = (source / "compile-rate.classpath").read_text("utf-8").strip()
            parts = [str(source / "target" / "classes"), own, libraries]
            (root / f"{project}.cp").write_text(os.pathsep.join(filter(None, parts)), "utf-8")
        for index, row in enumerate(tests):
            original = (repo / row["test"]).read_text(encoding="utf-8")
            name = Path(row["test"]).name
            path = files[row["project"]].get(name.removesuffix("Test.java"))
            found = path and re.search(
                r"^\s*package\s+([\w.]+)", path.read_text("utf-8", errors="ignore"), re.MULTILINE
            )
            package = found.group(1) if found else ""
            try:
                code = ensure_package(extract_java_code(original), package)
            except GenerationError:
                code = ensure_package(original, package)
            target = root / f"{index}.java"
            target.write_text(code, encoding="utf-8")
            lines.append(f"{index}\t{root / row['project']}.cp\t{name}\t{target}")

        def run(part: int) -> list[str]:
            listing = root / f"list{part}.tsv"
            listing.write_text("\n".join(lines[part::jobs]) + "\n", encoding="utf-8")
            java = ["java", "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-Xmx2g"]
            java += [str(HERE / "ListErrors.java"), str(listing)]
            result = subprocess.run(java, capture_output=True, encoding="utf-8", check=True)
            return result.stdout.split("\n")

        with ThreadPoolExecutor(jobs) as pool:
            output = [line for part in pool.map(run, range(jobs)) for line in part if line]
    # A tab inside a message is already a space, so each line has four fields.
    seen = {}
    for line in output:
        index, error, message, _ = line.split("\t")
        if error != "OK":
            key = int(index), error.removeprefix("compiler.err."), message
            seen.setdefault(key, None)
    return [
        {"project": tests[i]["project"], "test": tests[i]["test"], "error": error, "message": text}
        for i, error, text in sorted(seen, key=lambda key: key[0])
    ]


def write(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(path.name, len(rows))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("--repo", "--code", "--workdir", "--output"):
        parser.add_argument(name, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    repo, work = args.repo.resolve(), args.workdir.resolve()
    with (repo / "docs/benchmarks/compile-rate/per-test.csv").open(encoding="utf-8") as handle:
        tests = list(csv.DictReader(handle))
    classes: dict[str, list[str]] = {}
    for row in tests:
        name = Path(row["test"]).stem.removesuffix("Test")
        classes.setdefault(row["project"], []).append(name)
    files = {project: main_sources(work / "src" / project) for project in classes}
    types = [
        {"project": project, "package": package, "type": name}
        for project in files
        for package, name in compiled_types(work / "src" / project / "target" / "classes")
    ]
    write(args.output / "project-types.csv", types)
    code = str(args.code.resolve())
    with ProcessPoolExecutor(args.jobs) as pool:
        tasks = [
            pool.submit(delivered, code, str(work / "src" / project), names)
            for project, names in classes.items()
        ]
        write(args.output / "delivered-types.csv", [r for task in tasks for r in task.result()])
    errors = compile_errors(repo, work, tests, files, args.jobs)
    write(args.output / "compile-errors.csv", errors)


if __name__ == "__main__":
    main()

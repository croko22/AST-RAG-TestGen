"""Download HumanEval-Java at a pinned commit and build it with Maven.

The sources come from the MUTGEN artifact (https://arxiv.org/abs/2506.02954),
which has no licence, so they are never committed. The output folder holds one
Maven project with every subject, ``subjects.csv``, and two manifests: all
subjects, and the 104 listed in MUTGEN's ``index_humaneval_java.csv``.

Usage (from the repository root):
    python scripts/prepare_humaneval_java.py

Subjects that do not compile are moved to ``<output>/failed`` and listed, and the
exit code is 1. Requires git, Maven and a JDK 11 or newer. No model calls.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from core.parsing.parser import JavaParser
from postproc._runner import CommandResult, run_command
from postproc.diagnostics import parse_javac_diagnostics

REPOSITORY = "https://github.com/Amocy-Wang/MUTGEN.git"
COMMIT = "69dd37ddfab16b8c5efd22117dc3d213ab05418d"
# SHA-256 over the names and bytes of the sources and the index at COMMIT.
CHECKSUM = "d66361a1afa7650e4dcd7f2c134fc77d1db93ce011259d1cf8b86c2021fb1786"
SOURCES = "HumanEval-Java_fromscratch/backup/src/main/java/original"
INDEX = "index_humaneval_java.csv"

# Relative to the repository root, like the committed manifest's project_root.
DEFAULT_OUTPUT = "datasets/humaneval-java"
MAIN_DIR = "src/main/java/original"
CLASSES_DIR = "target/classes"
# EvoSuite needs classes compiled for Java 11 or older.
JAVA_RELEASE = 11
COMPILE = "mvn -B -q clean compile"

POM = f"""<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>original</groupId>
  <artifactId>humaneval-java</artifactId>
  <version>1.0.0</version>

  <properties>
    <maven.compiler.release>{JAVA_RELEASE}</maven.compiler.release>
    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
  </properties>

  <dependencies>
    <dependency>
      <groupId>org.junit.jupiter</groupId>
      <artifactId>junit-jupiter</artifactId>
      <version>5.10.2</version>
      <scope>test</scope>
    </dependency>
  </dependencies>

  <build>
    <plugins>
      <plugin>
        <artifactId>maven-compiler-plugin</artifactId>
        <version>3.13.0</version>
      </plugin>
      <plugin>
        <artifactId>maven-surefire-plugin</artifactId>
        <version>3.2.5</version>
      </plugin>
      <plugin>
        <groupId>org.jacoco</groupId>
        <artifactId>jacoco-maven-plugin</artifactId>
        <version>0.8.12</version>
        <executions>
          <execution>
            <goals>
              <goal>prepare-agent</goal>
            </goals>
          </execution>
        </executions>
      </plugin>
      <plugin>
        <groupId>org.pitest</groupId>
        <artifactId>pitest-maven</artifactId>
        <version>1.18.0</version>
        <dependencies>
          <dependency>
            <groupId>org.pitest</groupId>
            <artifactId>pitest-junit5-plugin</artifactId>
            <version>1.2.1</version>
          </dependency>
        </dependencies>
        <configuration>
          <targetClasses>
            <param>original.*</param>
          </targetClasses>
          <targetTests>
            <param>original.*Test</param>
          </targetTests>
          <outputFormats>
            <param>XML</param>
          </outputFormats>
          <timestampedReports>false</timestampedReports>
        </configuration>
      </plugin>
    </plugins>
  </build>
</project>
"""

EVALUATION = {
    "compile_cmd": "mvn -B -q test-compile",
    "test_cmd": "mvn -B test",
    "coverage_cmd": "mvn -B -q test jacoco:report",
    "pit_cmd": "mvn -B -q test-compile org.pitest:pitest-maven:mutationCoverage",
    "run_pit": True,
}

Runner = Callable[[str, Path], CommandResult]


def fetch(checkout: Path) -> None:
    """Clone the pinned commit into an empty folder. Line endings are kept as stored."""
    for command in (
        "git init -q",
        "git config core.autocrlf false",
        f"git fetch -q --depth 1 {REPOSITORY} {COMMIT}",
        "git checkout -q FETCH_HEAD",
    ):
        result = run_command(command, checkout)
        if not result.success:
            raise RuntimeError(f"{command} failed:\n{result.stderr[-2000:]}")


def checksum(checkout: Path) -> str:
    """Hash the files this script reads."""
    files = sorted((checkout / SOURCES).glob("*.java"), key=lambda path: path.name)
    digest = hashlib.sha256()
    for path in [*files, checkout / INDEX]:
        content = path.read_bytes()
        digest.update(f"{path.name}\0{len(content)}\0".encode())
        digest.update(content)
    return digest.hexdigest()


def verify(checkout: Path) -> None:
    actual = checksum(checkout)
    if actual != CHECKSUM:
        raise RuntimeError(f"checksum mismatch: expected {CHECKSUM}, got {actual}")


def _clear(output: Path) -> None:
    """Remove an earlier run's files, and nothing that this script did not create."""
    if not output.exists() or not any(output.iterdir()):
        return
    pom = output / "pom.xml"
    if not pom.is_file() or "<artifactId>humaneval-java</artifactId>" not in pom.read_text("utf-8"):
        raise RuntimeError(f"{output} is not empty and was not created by this script")
    for name in ("src", "target", "failed"):
        shutil.rmtree(output / name, ignore_errors=True)


def _copy_subjects(checkout: Path, output: Path) -> list[dict]:
    """Copy each ``id_N.java`` as ``<ClassName>.java``, so tools can find the class."""
    paper = set((checkout / INDEX).read_text(encoding="utf-8").split())
    sources = sorted((checkout / SOURCES).glob("*.java"), key=lambda p: (len(p.stem), p.stem))
    unknown = paper - {path.stem for path in sources}
    if unknown:
        raise RuntimeError(f"ids in {INDEX} with no source: {', '.join(sorted(unknown))}")

    main_dir = output / MAIN_DIR
    main_dir.mkdir(parents=True, exist_ok=True)
    parser = JavaParser()
    rows = []
    for source in sources:
        name = parser.parse_file(str(source)).name
        target = main_dir / f"{name}.java"
        if target.exists():
            raise RuntimeError(f"two subjects declare the class {name}")
        shutil.copyfile(source, target)
        rows.append(
            {
                "id": source.stem,
                "class_name": f"original.{name}",
                "source_file": f"{MAIN_DIR}/{name}.java",
                "classes_dir": CLASSES_DIR,
                "in_paper_index": "yes" if source.stem in paper else "no",
                "build": "ok",
            }
        )
    return rows


def _build(output: Path, rows: list[dict], run: Runner) -> None:
    """Compile the project, setting failing subjects aside until the rest builds.

    One pass is not enough: javac can stop before it reports every broken file.
    """
    by_file = {Path(row["source_file"]).name: row for row in rows}
    while True:
        result = run(COMPILE, output)
        if result.success:
            return
        log = f"{result.stdout}\n{result.stderr}"
        broken = {
            Path(diagnostic.file).name
            for diagnostic in parse_javac_diagnostics(log)
            if diagnostic.file
        }
        broken = {name for name in broken if (output / MAIN_DIR / name).is_file()}
        if not broken:
            raise RuntimeError(f"{COMPILE} failed:\n{log[-2000:]}")
        for name in sorted(broken):
            (output / "failed").mkdir(exist_ok=True)
            (output / MAIN_DIR / name).replace(output / "failed" / name)
            by_file[name]["build"] = "failed"
            print(f"{by_file[name]['id']}: does not compile ({name})", file=sys.stderr)


def make_manifest(rows: list[dict], project_root: str) -> dict:
    """Describe the subjects that build as a benchmark manifest."""
    return {
        "manifest_version": 1,
        "project_root": project_root,
        "dataset": [
            {"id": row["id"], "java_file": row["source_file"]}
            for row in rows
            if row["build"] == "ok"
        ],
        "matrix": {"providers": [{"name": "nvidia", "model": "meta/llama-3.3-70b-instruct"}]},
        "run": {"trials": 1, "seed": 42, "max_dependencies": 1, "timeout_seconds": 300},
        "evaluation": EVALUATION,
    }


def prepare(
    checkout: Path, output: Path, run: Runner = run_command, project_root: str | None = None
) -> list[dict]:
    """Build the dataset from a checkout and return one row per subject."""
    _clear(output)
    output.mkdir(parents=True, exist_ok=True)
    (output / "pom.xml").write_text(POM, encoding="utf-8")
    rows = _copy_subjects(checkout, output)
    _build(output, rows, run)

    with (output / "subjects.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    project_root = project_root or output.as_posix()
    paper = [row for row in rows if row["in_paper_index"] == "yes"]
    for name, subset in (("manifest.json", rows), ("manifest-paper-104.json", paper)):
        text = json.dumps(make_manifest(subset, project_root), indent=2) + "\n"
        (output / name).write_text(text, encoding="utf-8", newline="\n")
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help="Folder for the prepared dataset.")
    args = parser.parse_args(argv)

    # The download gets its own new folder, away from the repository.
    with tempfile.TemporaryDirectory(prefix="mutgen_", ignore_cleanup_errors=True) as temp:
        checkout = Path(temp)
        fetch(checkout)
        verify(checkout)
        rows = prepare(checkout, Path(args.output), project_root=Path(args.output).as_posix())

    failed = [row["id"] for row in rows if row["build"] != "ok"]
    paper = sum(row["in_paper_index"] == "yes" for row in rows)
    print(f"{len(rows) - len(failed)} of {len(rows)} subjects compile for Java {JAVA_RELEASE}.")
    print(f"{paper} are in {INDEX}.")
    print(f"Failed: {', '.join(failed) or 'none'}")
    print(f"Subject list: {Path(args.output) / 'subjects.csv'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

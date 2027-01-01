#!/usr/bin/env python3
"""Was the fact behind each compile error in the prompt, or did the model never see it?

Reads the errors that scripts/measure_free_repair.py leaves after the format and import
fixes. For each one it takes, from the message of javac, the declaration that the test got
wrong, and checks whether the June 2026 prompt contained it. It makes no model calls.

    python scripts/classify_compile_errors.py --workdir /tmp/compile-rate
    python scripts/classify_compile_errors.py --agreement labels.csv

The June prompt had the whole source of the class under test, and for each delivered
dependency its method signatures, but not its constructors, fields or modifiers.
"""

from __future__ import annotations

import argparse
import csv
import random
import re
import subprocess
import sys
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts import measure_effectiveness as effectiveness
from scripts.measure_free_repair import OUTPUT_DIR as REPAIR_DIR
from scripts.measure_free_repair import java, main_packages, project_types

OUTPUT_DIR = REPO_ROOT / "docs" / "benchmarks" / "error-causes"
VERDICTS = ["in_prompt", "not_in_prompt", "library", "invented", "test_code", "undetermined"]
SYNTAX = re.compile(
    r"expected\d?$|not\.stmt|illegal\.|premature|unclosed|orphaned|already\.defined|"
    r"class\.public\.should|missing\.ret|void\.not\.allowed"
)
Fact = tuple[str, str]


@dataclass(frozen=True)
class Knowledge:
    """What is needed to judge one test: its names, the prompt and the types that exist."""

    cut: str
    test: str
    delivered: set[str]
    project: set[str]
    library: set[str]


def _plain(name: str) -> str:
    """Remove type arguments and array brackets."""
    return re.sub(r"<.*|\[\]", "", name).strip(" ;,")


def needed_fact(code: str, message: str) -> Fact | None:
    """Return the kind and the owner of the declaration that the test got wrong."""
    key = code.removeprefix("compiler.err.")
    if key.startswith("cant.resolve"):
        symbol = re.search(r"symbol: (\w+) ([\w.$]+)", message)
        place = re.search(r"location: (?:variable \S+ of type|@?\w+) ([\w.$]+)", message)
        if not symbol:
            return None
        kind, name = symbol.groups()
        if "location: package " in message:
            return "type", name  # A wrong package in an import: the type may exist elsewhere.
        in_test = place is None or place[1].endswith("Test") or "Test." in place[1]
        if kind == "class" or (kind == "variable" and in_test and re.match(r"[A-Z]\w*[a-z]", name)):
            return ("type", name) if in_test else ("type", f"{place[1]}.{name}")
        kind = {"variable": "field"}.get(kind, kind)
        return (kind, place[1]) if place else None
    if key == "doesnt.exist":
        found = re.match(r"package (?:[a-z]\w*\.)*([A-Z]\w*) does not exist", message)
        return ("type", found[1]) if found else None  # ``Foo.bar`` with an unknown Foo
    if key == "cant.apply.symbol":
        found = re.search(
            r"(constructor|method) \S+ in (?:class|interface|enum|record) (\S+)", message
        )
        return (found[1], _plain(found[2])) if found else None
    if key == "cant.apply.symbols":
        kind = re.search(r"no suitable (constructor|method) found", message)
        found = re.search(r"(?:constructor|method) (?:<[^(]*?>)?([\w.$]+)\.\w+\(", message)
        return (kind[1], found[1]) if kind and found else None
    if key == "report.access":
        found = re.match(r"([\w.$<>]+)(\(?).* has (?:private|protected) access in (\S+)", message)
        if not found:
            return None
        owner = _plain(found[3])
        if not found[2]:
            return "field", owner
        return ("constructor" if found[1] == owner.rpartition(".")[2] else "method"), owner
    if key == "abstract.cant.be.instantiated":
        return "declaration", _plain(message.split(" is abstract")[0])
    if key == "does.not.override.abstract":
        found = re.search(r" in (\S+)$", message)
        return ("method", _plain(found[1])) if found else None
    if key == "not.def.public.cant.access":
        member = re.match(r"\S*\(.*\) is not public in (\S+?);", message)
        return ("method", _plain(member[1])) if member else ("declaration", message.split(" ")[0])
    return None


def decide(fact: Fact | None, known: Knowledge) -> str:
    """Say where the model could have found the fact."""
    if fact is None:
        return "undetermined"
    kind, owner = fact
    if owner == known.test or owner.startswith(known.test + "."):
        return "test_code"
    if owner == known.cut or owner.startswith(known.cut + "."):
        return "in_prompt"
    suffix = "." + owner
    project = sorted(name for name in known.project if name == owner or name.endswith(suffix))
    if project:
        if any(name == known.cut or name.startswith(known.cut + ".") for name in project):
            return "in_prompt"
        top = [next(p for p in name.split(".") if p[:1].isupper()) for name in project]
        sent = any(name in known.delivered for name in top)
        # The prompt gave the methods of a dependency and its name, and nothing else.
        return "in_prompt" if sent and kind in ("method", "type") else "not_in_prompt"
    if owner in known.library or any(name.endswith(suffix) for name in known.library):
        return "library"
    return "invented"


def library_types(classpath: str, jdk: list[str]) -> set[str]:
    """List every named type of the JDK packages and of the jars in a classpath."""
    found = set(jdk)
    for entry in re.split(r"[;\n]", classpath):
        if entry.endswith(".jar") and Path(entry).exists():
            with zipfile.ZipFile(entry) as jar:
                names = [n[:-6] for n in jar.namelist() if n.endswith(".class")]
            found |= {
                n.replace("/", ".").replace("$", ".") for n in names if not re.search(r"\$\d", n)
            }
    return found


def cohen_kappa(first: list[str], second: list[str]) -> float:
    """Agreement between two raters beyond chance."""
    total = len(first)
    agree = sum(a == b for a, b in zip(first, second, strict=True)) / total
    a, b = Counter(first), Counter(second)
    chance = sum(a[label] * b[label] for label in a) / total**2
    return 1.0 if chance == 1 else round((agree - chance) / (1 - chance), 3)


def summarize(rows: list[dict]) -> list[dict]:
    """Count errors and files for each verdict."""
    files = defaultdict(set)
    for row in rows:
        files[row["test"]].add(row["verdict"])
    outside = {"not_in_prompt", "undetermined"}
    print(
        f"Files where every error may come from a fact that was not in the prompt: at least "
        f"{sum(found == {'not_in_prompt'} for found in files.values())}, at most "
        f"{sum(found <= outside for found in files.values())} of {len(files)}"
    )
    return [
        {
            "verdict": verdict,
            "errors": sum(row["verdict"] == verdict for row in rows),
            "files_with_any": sum(verdict in found for found in files.values()),
            "files_with_only": sum(found == {verdict} for found in files.values()),
        }
        for verdict in VERDICTS
    ] + [
        {
            "verdict": "TOTAL",
            "errors": len(rows),
            "files_with_any": len(files),
            "files_with_only": "",
        }
    ]


def labelling_sheet(rows: list[dict], size: int, seed: int) -> list[dict]:
    """Draw errors for the manual check, at most one per file, without the verdict."""
    by_file = defaultdict(list)
    for row in rows:
        by_file[row["test"]].append(row)
    rng = random.Random(seed)
    chosen = rng.sample(sorted(by_file), min(size, len(by_file)))
    fields = ["project", "test", "line", "error", "message"]
    return [
        {"id": row["id"], **{f: row[f] for f in fields}, "rater_1": "", "rater_2": ""}
        for row in (rng.choice(by_file[test]) for test in chosen)
    ]


def agreement(labels: Path, rows: dict[str, str]) -> None:
    """Print the agreement between both raters, and of each one with the script."""
    with labels.open(encoding="utf-8") as handle:
        sheet = [r for r in csv.DictReader(handle) if r["rater_1"] and r["rater_2"]]
    if not sheet:
        raise SystemExit("No row has both labels.")
    one, two = [r["rater_1"] for r in sheet], [r["rater_2"] for r in sheet]
    script = [rows[r["id"]] for r in sheet]
    for name, a, b in (
        ("raters", one, two),
        ("rater 1/script", one, script),
        ("rater 2/script", two, script),
    ):
        same = sum(x == y for x, y in zip(a, b, strict=True))
        print(f"{name}: {same} of {len(a)} equal, kappa {cohen_kappa(a, b)}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, help="Folder of the compile run.")
    parser.add_argument("--errors", type=Path, default=REPAIR_DIR / "errors.csv")
    parser.add_argument("--delivered", type=Path, default=OUTPUT_DIR / "june-delivered.csv")
    parser.add_argument("--output", type=Path, default=OUTPUT_DIR)
    parser.add_argument("--sample", type=int, default=100, help="Errors to label by hand.")
    parser.add_argument("--agreement", type=Path, help="Labelled sheet: only print the agreement.")
    args = parser.parse_args(argv)
    if args.agreement:
        with (args.output / "per-error.csv").open(encoding="utf-8") as handle:
            agreement(args.agreement, {r["id"]: r["verdict"] for r in csv.DictReader(handle)})
        return 0
    if args.workdir is None:
        parser.error("--workdir is required")

    with args.delivered.open(encoding="utf-8") as handle:
        delivered = {
            (r["project"], r["class"]): set(r["types"].split()) for r in csv.DictReader(handle)
        }
    with args.errors.open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    jdk = subprocess.run(
        java("--jdk-types"), capture_output=True, text=True, check=True
    ).stdout.split()
    workdir, projects = args.workdir.resolve(), {}
    for number, row in enumerate(rows):
        project = Path(row["test"]).parts[2]
        if project not in projects:
            source = workdir / "src" / project
            own = set().union(*project_types(source / "target" / "classes").values())
            libraries = library_types(effectiveness.library_classpath(workdir, project), jdk)
            projects[project] = main_packages(source), own, libraries - own
        packages, own, libraries = projects[project]
        test = Path(row["test"]).stem
        cut = test.removesuffix("Test")
        prefix = packages[cut] + "." if packages.get(cut) else ""
        known = Knowledge(
            prefix + cut, prefix + test, delivered.get((project, cut), set()), own, libraries
        )
        if SYNTAX.search(row["error"]):
            fact, verdict = None, "test_code"
        else:
            fact = needed_fact(row["error"], row["message"])
            verdict = decide(fact, known)
        kind, owner = fact or ("", "")
        row.update(id=number, project=project, kind=kind, owner=owner, verdict=verdict)
        row["class_under_test"] = int(owner == known.cut or owner.startswith(known.cut + "."))
    fields = ["id", "project", "test", "line", "error", "kind", "owner", "class_under_test"]
    fields += ["verdict", "message"]
    effectiveness.write_csv(
        args.output / "per-error.csv", [{f: r[f] for f in fields} for r in rows]
    )
    table = summarize(rows)
    effectiveness.write_csv(args.output / "summary.csv", table)
    sheet = args.output / "labels.csv"
    if not sheet.exists():  # Never overwrite labels made by hand.
        effectiveness.write_csv(sheet, labelling_sheet(rows, args.sample, seed=2027))
    for line in table:
        print(*line.values(), sep="\t")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Write the published results as LaTeX commands, so that no text copies a number by hand.

Every value comes from docs/benchmarks at one commit of this repository, by default the
last one of origin/main. It runs no test and makes no model calls.

    python scripts/export_numbers.py --output ../paper/numbers.tex
    python scripts/export_numbers.py --check ../paper/numbers.tex

``--check`` changes nothing. It fails when a value of the file is no longer the published one.
Values have a decimal point and no thousands separator: let ``siunitx`` format them, for
example ``\\num{\\CompiledPct}``.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import importlib.util
import io
import re
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA = "docs/benchmarks"
TESTS = "results/nvidia"  # The saved tests that the CSV files describe.
ANALYSIS = "format-fixes-and-context"
SYMBOL = ("cant.resolve",)
HIDDEN = ("report.access", "not.def.public.cant.access")
TYPES = ("prob.found.req", "cant.apply.symbol")
CLASS_NAME = ("class.public.should.be.in.file",)
# Bins of the figure: label in context_vs_compile.py -> name of the command.
CONTEXT = {
    "uses no project type": "Unused",
    "all of them in the prompt": "Complete",
    "one missing": "MissingOne",
    "two or three missing": "MissingTwo",
    "four or more missing": "MissingFour",
}
Numbers = dict[str, tuple[str, str]]


def fixed(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}"


def error_family(status: str, error: str) -> str:
    """Group the first compiler error of a file."""
    if status in ("ok", "syntax"):
        return status.capitalize()
    key = error.removeprefix("compiler.err.")
    groups = {"Symbol": SYMBOL, "Hidden": HIDDEN, "Types": TYPES, "ClassName": CLASS_NAME}
    return next((name for name, starts in groups.items() if key.startswith(starts)), "Other")


def _module(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Collector:
    """Reads the CSV files of one commit and keeps each value with its source."""

    def __init__(self, root: Path) -> None:
        self.root, self.numbers = root, {}

    def rows(self, name: str) -> list[dict]:
        with (self.root / DATA / name).open(encoding="utf-8") as handle:
            return list(csv.DictReader(handle))

    def add(self, source: str, **values: object) -> None:
        for name, value in values.items():
            text = fixed(value) if isinstance(value, float) else str(value)
            self.numbers[name] = (text, source)


def _by_project(rows: list[dict]) -> dict[str, dict]:
    return {row["project"]: row for row in rows}


def _compilation(c: Collector, wilson) -> None:
    source = "compile-rate/summary.csv"
    projects = _by_project(c.rows(source))
    total = projects["TOTAL"]
    saved, compiled = int(total["saved"]), int(total["compiled"])
    low, high = wilson(compiled, saved)
    collections, cli = projects["commons-collections4"], projects["commons-cli"]
    largest = sorted(int(row["saved"]) for name, row in projects.items() if name != "TOTAL")[-2:]
    c.add(
        source,
        Attempts=total["attempts"],
        Saved=saved,
        SavedPct=100 * saved / int(total["attempts"]),
        ValidJava=total["syntax_valid"],
        ValidJavaPct=100 * int(total["syntax_valid"]) / saved,
        Compiled=compiled,
        CompiledPct=100 * compiled / saved,
        CompiledLow=low,
        CompiledHigh=high,
        Failed=saved - compiled,
        CollectionsCompiled=collections["compiled"],
        CollectionsCompiledPct=collections["compiled_pct_of_saved"],
        CliSaved=cli["saved"],
        NotCliSaved=saved - int(cli["saved"]),
        LargestTwoPct=fixed(100 * sum(largest) / saved, 0),
    )


def _format_fixes(c: Collector, wilson) -> None:
    source = f"{ANALYSIS}/format-fixes.csv"
    rows = c.rows(source)
    count = {}
    for suffix, prefix in (("", "as_generated"), ("Package", "package"), ("Fixed", "package_code")):
        found = Counter(error_family(r[prefix], r[f"{prefix}_error"]) for r in rows)
        count[suffix] = found
        for family in ("Symbol", "Hidden", "Types", "Syntax", "ClassName", "Other"):
            c.add(source, **{f"Error{family}{suffix}": found[family]})
    failed = len(rows) - count[""]["Ok"]
    for family in ("Symbol", "Hidden", "Syntax"):
        c.add(source, **{f"Error{family}Pct": 100 * count[""][family] / failed})
    package, both = count["Package"]["Ok"], count["Fixed"]["Ok"]
    low, high = wilson(both, len(rows))
    repaired = count["Package"]["Syntax"] - count["Fixed"]["Syntax"]
    ice = [r for r in rows if r["project"] == "ice4j"]
    c.add(
        source,
        PackageCompiled=package,
        PackageFailed=len(rows) - package,
        PackageRecovered=package - count[""]["Ok"],
        FixedCompiled=both,
        FixedFailed=len(rows) - both,
        FixedPct=100 * both / len(rows),
        FixedLow=low,
        FixedHigh=high,
        Recovered=both - count[""]["Ok"],
        SyntaxRepaired=repaired,
        SyntaxStillFails=repaired - (both - package),
        ErrorSymbolOrTypesFixed=count["Fixed"]["Symbol"] + count["Fixed"]["Types"],
        IceCompiled=sum(r["as_generated"] == "ok" for r in ice),
        IceFixed=sum(r["package_code"] == "ok" for r in ice),
    )


def _missing_package(c: Collector) -> None:
    """Count the tests without a package line, also those whose class was not located."""
    line = re.compile(r"^\s*package\s+[\w.]+\s*;", re.MULTILINE)
    tests = [c.root / row["test"] for row in c.rows("compile-rate/per-test.csv")]
    c.add(TESTS, NoPackage=sum(not line.search(path.read_text("utf-8")) for path in tests))


def _effectiveness(c: Collector) -> None:
    source = "effectiveness/per-test.csv"
    rows = c.rows(source)
    saved = int(c.numbers["Saved"][0])
    ran = [r for r in rows if r["tests"] != ""]
    some = sum(int(r["passed"]) > 0 for r in ran)
    full = sum(r["tests"] == r["passed"] and int(r["tests"]) > 0 for r in ran)
    failures = Counter()
    for name in (r["first_failure"] for r in ran if r["first_failure"]):
        # "Wanted" starts the message of a Mockito verification that failed.
        mockito = name.startswith("org.mockito") or name == "Wanted"
        failures["Mockito" if mockito else "Assertion" if "Assertion" in name else "Exception"] += 1
    c.add(
        source,
        SomePass=some,
        SomePassPct=100 * some / saved,
        AllPass=full,
        AllPassPct=100 * full / saved,
        SomeFail=sum(failures.values()),
        **{f"First{name}": count for name, count in failures.items()},
    )
    source = "effectiveness/summary.csv"
    projects = _by_project(c.rows(source))
    total, ice = projects["TOTAL"], projects["ice4j"]
    nothing = sum(r["passed"] == "0" and r["line_pct"] != "" for r in ran)
    c.add(
        source,
        Methods=total["methods"],
        MethodsPassed=total["methods_passed"],
        MethodsPassedPct=100 * int(total["methods_passed"]) / int(total["methods"]),
        LineCompiled=total["line_pct_compiled"],
        BranchCompiled=total["branch_pct_compiled"],
        MutationCompiled=total["mutation_pct_measured"],
        MutationWithFailing=total["mutation_pct_with_failing"],
        LineN=total["line_n"],
        BranchN=total["branch_n"],
        MutationN=total["mutation_n"],
        NothingPassesN=nothing,
        LineSaved=total["line_pct_all_saved"],
        IceLineCompiled=ice["line_pct_compiled"],
        IceLineSaved=ice["line_pct_all_saved"],
    )
    source = f"{ANALYSIS}/recovered-tests.csv"
    recovered = [r for r in c.rows(source) if r["tests"]]
    passed, methods = (sum(int(r[key]) for r in recovered) for key in ("passed", "tests"))
    line = [float(r["line_pct"]) for r in recovered if r["line_pct"]]
    before = [float(r["line_pct"]) for r in rows if r["line_pct"]]
    complete = sum(r["tests"] == r["passed"] and int(r["tests"]) > 0 for r in recovered)
    c.add(
        source,
        RecoveredAllPass=complete,
        RecoveredSomePass=sum(int(r["passed"]) > 0 for r in recovered),
        RecoveredPassed=passed,
        RecoveredMethods=methods,
        RecoveredPassedPct=100 * passed / methods,
        RecoveredLine=sum(line) / len(line),
        RecoveredLineN=len(line),
        FixedAllPass=full + complete,
        FixedAllPassPct=100 * (full + complete) / saved,
        FixedLineSaved=sum(before + line) / saved,
    )


def _smells(c: Collector) -> None:
    source = "test-smells/summary.csv"
    total = next(r for r in c.rows(source) if (r["project"], r["scope"]) == ("TOTAL", "compiled"))
    names = {"EA": "Eager", "AR": "Roulette", "MNT": "Magic", "UT": "Unknown"}
    c.add(source, **{f"Smell{name}": fixed(float(total[key]), 2) for key, name in names.items()})


def _context(c: Collector, analysis: ModuleType) -> None:
    source = "context-coverage/summary.csv"
    total = _by_project(c.rows(source))["TOTAL"]
    same, other = int(total["same_package_types"]), int(total["other_package_types"])
    got_same, got_other = (
        int(total["same_package_in_prompt"]),
        int(total["other_package_in_prompt"]),
    )
    c.add(
        source,
        Classes=total["classes"],
        ClassesUsingTypes=total["classes_using_project_types"],
        ClassesNoneSent=total["classes_with_no_context"],
        UsedTypes=same + other,
        SentTypes=got_same + got_other,
        SentTypesPct=100 * (got_same + got_other) / (same + other),
        SameTypes=same,
        SameSent=got_same,
        SameSentPct=100 * got_same / same,
        OtherTypes=other,
        OtherSent=got_other,
        OtherSentPct=100 * got_other / other,
    )
    source = "context-coverage/current-limit-30.csv"
    now = _by_project(c.rows(source))["TOTAL"]
    # A type over the limit was found, and only then left out.
    parts = ("same_package_in_prompt", "other_package_in_prompt", "over_limit")
    c.add(source, FoundTypesPct=100 * sum(int(now[part]) for part in parts) / (same + other))

    # The published script prints the bins and the odds ratios.
    source, output, argv = f"{ANALYSIS}/context_vs_compile.py", io.StringIO(), sys.argv
    sys.argv = [analysis.__name__, "--repo", str(c.root)]
    try:
        with contextlib.redirect_stdout(output):
            analysis.main()
    finally:
        sys.argv = argv
    for suffix, part in zip(("", "Fixed"), output.getvalue().split("== ")[1:], strict=True):
        c.add(source, Located=re.search(r": (\d+) tests", part)[1])
        for label, name in CONTEXT.items():
            row = re.search(rf"{label} +n= *(\d+) ok= *(\d+) .*median LOC ([\d.]+)", part)
            size, hits = int(row[1]), int(row[2])
            rate, (low, high) = 100 * hits / size, analysis.wilson(hits, size)
            c.add(
                source,
                **{
                    f"{name}N": size,
                    f"{name}Loc": row[3].removesuffix(".0"),
                    f"{name}Pct{suffix}": rate,
                    f"{name}Up{suffix}": high - rate,
                    f"{name}Down{suffix}": rate - low,
                },
            )
        odds = re.search(r"OR=([\d.]+), p=([\d.]+)", part)
        c.add(
            source,
            **{f"Odds{suffix}": odds[1], f"OddsP{suffix}": fixed(float(odds[2]), 3)},
        )


def _causes(c: Collector, analysis: ModuleType) -> None:
    source = f"{ANALYSIS}/error-causes.csv"
    files = defaultdict(set)
    for row in c.rows(source):
        files[row["test"]].add(row["group"])
    groups = {
        "CauseAbsent": analysis.ABSENT,
        "CauseAbsentOrName": analysis.ABSENT | {analysis.NAME_NOT_SENT},
        "CauseTarget": {analysis.UNDER_TEST},
        "CauseMismatch": {analysis.MISMATCH},
    }
    for name, wanted in groups.items():
        count = sum(bool(found & wanted) for found in files.values())
        c.add(source, **{name: count, f"{name}Pct": 100 * count / len(files)})


def collect(root: Path) -> Numbers:
    """Calculate every number from the files below ``root``."""
    c, folder = Collector(root), root / DATA / ANALYSIS
    context = _module(folder / "context_vs_compile.py")
    _compilation(c, context.wilson)
    _format_fixes(c, context.wilson)
    _missing_package(c)
    _effectiveness(c)
    _smells(c)
    _context(c, context)
    _causes(c, _module(folder / "error_causes.py"))
    return c.numbers


def _git(*arguments: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(REPO_ROOT), *arguments], capture_output=True, check=True
    ).stdout


def load(ref: str) -> tuple[Numbers, str]:
    """Calculate the numbers at a commit, without touching the working tree."""
    if ref.startswith("origin/"):
        try:
            _git("fetch", "--quiet", "origin", ref.removeprefix("origin/"))
        except subprocess.CalledProcessError:
            print(f"warning: no connection, {ref} may be old", file=sys.stderr)
    commit = _git("rev-parse", "--short", f"{ref}^{{commit}}").decode().strip()
    with tempfile.TemporaryDirectory(prefix="numbers_") as folder:
        with tarfile.open(fileobj=io.BytesIO(_git("archive", commit, DATA, TESTS))) as archive:
            archive.extractall(folder, filter="data")
        return collect(Path(folder)), commit


def render(numbers: Numbers, commit: str) -> str:
    lines = [
        "% Generated by scripts/export_numbers.py of AST-RAG-TestGen. Do not edit it by hand.",
        f"% Commit: {commit}",
    ]
    previous = None
    for name, (value, source) in numbers.items():
        if source != previous:
            lines += ["", f"% {source}"]
            previous = source
        lines.append(f"\\newcommand{{\\{name}}}{{{value}}}")
    return "\n".join(lines) + "\n"


def parse(text: str) -> dict[str, str]:
    return dict(re.findall(r"^\\newcommand\{\\(\w+)\}\{([^}]*)\}", text, re.MULTILINE))


def differences(old: dict[str, str], new: Numbers) -> list[str]:
    """Describe what changed from the values of a file to the published ones."""
    found = []
    for name, (value, source) in new.items():
        if name not in old:
            found.append(f"{name}: new, {value} ({source})")
        elif old[name] != value:
            found.append(f"{name}: {old[name]} -> {value} ({source})")
    return found + [f"{name}: {old[name]} -> removed" for name in old if name not in new]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--output", type=Path, help="LaTeX file to write.")
    action.add_argument("--check", type=Path, help="LaTeX file to compare. Nothing is written.")
    parser.add_argument(
        "--ref", default="origin/main", help="Commit to read (default: %(default)s)."
    )
    args = parser.parse_args(argv)
    path = args.output or args.check
    old = parse(path.read_text("utf-8")) if path.exists() else {}
    if args.check and not old:
        parser.error(f"no numbers in {path}")
    numbers, commit = load(args.ref)
    changes = differences(old, numbers)
    for change in changes if old else []:
        print(change)
    if args.check:
        print(f"{path}: {len(changes)} differences with {args.ref} ({commit})")
        return int(bool(changes))
    path.write_text(render(numbers, commit), encoding="utf-8", newline="\n")
    print(f"{path}: {len(numbers)} numbers from {args.ref} ({commit})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Count, for the files that still fail after the format fixes, where the missing fact was.

For each compiler error it finds the declaration that the test got wrong, from the names in
the message of ``javac``, and checks whether the June 2026 prompt contained it. The prompt had
the whole source of the class under test and, for each delivered type, the signatures of its
methods: no constructors, no fields and no ``abstract``. A type mismatch does not say which
declaration was misread, so it is counted apart. Standard library only, no model calls.

Inputs, written by collect_error_inputs.py next to this script: compile-errors.csv,
delivered-types.csv and project-types.csv. Output: error-causes.csv, one row per error.

Usage: python error_causes.py
"""

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
UNDER_TEST = "class under test"
NOT_SENT = "project type not in the prompt"
PARTIAL = "constructor, field or modifier of a delivered type"
DELIVERED = "method of a delivered type"
NAME_NOT_SENT = "name of a project type not in the prompt"
NAME_SENT = "name of a delivered type"
OUTSIDE = "JDK, library or invented type"
MISMATCH = "type mismatch"
TEST = "syntax or the test class itself"
OTHER = "not classified"
# The needed declaration was not in the prompt. The wide count adds types that the test names
# without importing them, or with a wrong package, and that the prompt did not declare.
ABSENT = {NOT_SENT, PARTIAL}
SYNTAX = re.compile(
    r"expected\d?$|not\.stmt|illegal\.|premature|unclosed|orphaned|already\.defined|"
    r"class\.public\.should"
)
PLACE = r"location: (?:variable \S+ of type|class|interface|enum|@interface) ([\w.$]+)"


def needed_fact(error: str, message: str) -> tuple[str, str] | None:
    """Kind of the misused declaration, and the type that owns it as javac writes it."""
    if error.startswith("cant.resolve"):
        symbol = re.search(r"symbol: (\w+) (\w+)", message)
        if not symbol:
            return None
        kind, name = symbol.groups()
        package = re.search(r"location: package ([\w.]+)", message)
        place = re.search(PLACE, message)
        if kind == "class" or (kind == "variable" and re.match(r"[A-Z]\w*[a-z]", name)):
            if package:
                return "name", f"{package[1]}.{name}"
            return "name", name
        return ("field" if kind == "variable" else kind, place[1]) if place else None
    if error == "cant.apply.symbol":
        owner = r"(constructor|method) \S+ in (?:class|interface|enum|record) ([\w.$]+)"
        match = re.search(owner, message)
        return (match[1], match[2]) if match else None
    if error == "cant.apply.symbols":
        kind = re.search(r"no suitable (constructor|method) found", message)
        owner = re.search(r" (?:constructor|method) ([\w.$]+)\.(?:<[^(]*>)?\w+\(", message)
        return (kind[1], owner[1]) if kind and owner else None
    if error == "report.access":
        match = re.match(
            r"(?:<[^(]*>)?(\w+)(\(?).*has (?:private|protected) access in ([\w.$]+)", message
        )
        if not match:
            return None
        name, call, owner = match.groups()
        if not call:
            return "field", owner
        return ("constructor" if name == owner.rpartition(".")[2] else "method"), owner
    if error == "does.not.override.abstract":
        match = re.search(r" in ([\w.$]+)(?:<.*>)?$", message)
        return ("method", match[1]) if match else None
    if error == "abstract.cant.be.instantiated":
        return "modifier", message.split(" is abstract")[0]
    if error == "not.def.public.cant.access":
        match = re.search(r"\) is not public in ([\w.$]+?);", message)
        return ("method", match[1]) if match else ("modifier", message.split(" ")[0])
    if error == "ref.ambiguous":
        match = re.search(r" in ([\w.$]+) and (?:method|constructor) ", message)
        return ("method", match[1]) if match else None
    if error.startswith("override."):
        match = re.search(r"cannot (?:override|implement) .*?\) in ([\w.$]+)", message)
        return ("method", match[1]) if match else None
    if error == "doesnt.exist":  # Outer.Inner, when Outer was not imported.
        match = re.match(r"package ([A-Z]\w*) does not exist", message)
        return ("name", match[1]) if match else None
    return None


def read(name: str) -> list[dict]:
    with (HERE / name).open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


class Project:
    """The types of one project, by full name and by the names a test can write."""

    def __init__(self) -> None:
        self.full: set[str] = set()
        self.by_name: dict[str, set[str]] = defaultdict(set)
        self.packages: set[str] = set()

    def add(self, package: str, name: str) -> None:
        full = f"{package}.{name}" if package else name
        self.full.add(full)
        self.by_name[name.rpartition(".")[2]].add(full)
        self.packages.add(package)

    def find(self, kind: str, owner: str) -> set[str]:
        """Full names that ``owner`` can refer to; empty when it is not of the project."""
        if owner in self.full:
            return {owner}
        package, _, name = owner.rpartition(".")
        if kind == "name" and (not package or package in self.packages):
            return self.by_name.get(name, set())
        return {full for full in self.by_name.get(name, ()) if full.endswith("." + owner)}


def top_level(full: str) -> str:
    """First capitalized segment: ``org.a.Outer.Inner`` gives ``Outer``."""
    return next((part for part in full.split(".") if part[:1].isupper()), full)


def classify(row: dict, project: Project, prompt: set[str]) -> tuple[str, str, str]:
    """Return the group, the kind of fact and the owner for one error."""
    test = Path(row["test"]).stem
    target = test.removesuffix("Test")
    if SYNTAX.match(row["error"]):
        return TEST, "", ""
    if row["error"] == "prob.found.req":
        return MISMATCH, "", ""
    fact = needed_fact(row["error"], row["message"])
    if fact is None:
        return OTHER, "", ""
    kind, owner = fact
    if top_level(owner) == test:
        return TEST, kind, owner
    found = project.find(kind, owner)
    if not found:
        return OUTSIDE, kind, owner
    tops = {top_level(full) for full in found}
    if target in tops:
        return UNDER_TEST, kind, owner
    sent = bool(tops & prompt)
    if kind == "name":
        return (NAME_SENT if sent else NAME_NOT_SENT), kind, owner
    if not sent:
        return NOT_SENT, kind, owner
    return (DELIVERED if kind == "method" else PARTIAL), kind, owner


def main() -> None:
    prompt = {
        (row["project"], row["class"]): set(row["types_in_prompt"].split())
        for row in read("delivered-types.csv")
    }
    projects: dict[str, Project] = defaultdict(Project)
    for row in read("project-types.csv"):
        projects[row["project"]].add(row["package"], row["type"])
    files, rows = defaultdict(set), []
    for row in read("compile-errors.csv"):
        target = Path(row["test"]).stem.removesuffix("Test")
        sent = prompt.get((row["project"], target), set())
        group, kind, owner = classify(row, projects[row["project"]], sent)
        files[row["test"]].add(group)
        rows.append(
            {
                "test": row["test"],
                "error": row["error"],
                "group": group,
                "kind": kind,
                "owner": owner,
            }
        )
    with (HERE / "error-causes.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    def line(label: str, count: int) -> None:
        print(f"{count:5d}  {100 * count / len(files):4.1f}%  {label}")

    print(f"{len(files)} files fail; a file can be in more than one group")
    for name, count in Counter(g for groups in files.values() for g in groups).most_common():
        line(name, count)
    wide = ABSENT | {NAME_NOT_SENT}
    print()
    line(
        "some error needs a declaration absent from the prompt",
        sum(bool(g & ABSENT) for g in files.values()),
    )
    line(
        "the same, or names a type absent from the prompt",
        sum(bool(g & wide) for g in files.values()),
    )
    line(
        "every error needs a declaration or a type absent from the prompt",
        sum(g <= wide for g in files.values()),
    )


if __name__ == "__main__":
    main()

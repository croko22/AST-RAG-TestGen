"""Relate the project context each class received to whether its test compiled.

Observational: no arm was generated without context, so this shows an
association and not an effect. Standard library only.

Usage: python context_vs_compile.py --repo <AST-RAG-TestGen>
"""

import argparse
import csv
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent


def wilson(hits: int, total: int) -> tuple[float, float]:
    z, p = 1.959964, hits / total
    centre = p + z * z / (2 * total)
    spread = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return 100 * (centre - spread) / scale, 100 * (centre + spread) / scale


def describe(label: str, rows: list[dict]) -> None:
    hits = sum(row["ok"] for row in rows)
    low, high = wilson(hits, len(rows))
    loc = statistics.median(row["loc"] for row in rows)
    rate = 100 * hits / len(rows)
    print(
        f"{label:34s} n={len(rows):4d} ok={hits:4d} {rate:5.1f}% [{low:.1f}, {high:.1f}] median LOC {loc}"
    )


def stratified(rows: list[dict], group: str, seed: int = 2027, rounds: int = 10000) -> None:
    """Mantel-Haenszel odds ratio and permutation test within project and size quartile."""
    cuts = statistics.quantiles([row["loc"] for row in rows], n=4)
    strata = defaultdict(list)
    for row in rows:
        strata[row["project"], sum(row["loc"] > cut for cut in cuts)].append(row)
    num = den = 0.0
    for members in strata.values():
        a = sum(r[group] and r["ok"] for r in members)
        b = sum(r[group] and not r["ok"] for r in members)
        c = sum(not r[group] and r["ok"] for r in members)
        d = sum(not r[group] and not r["ok"] for r in members)
        num += a * d / len(members)
        den += b * c / len(members)
    observed = sum(r[group] and r["ok"] for r in rows)
    expected = sum(
        sum(r[group] for r in m) * sum(r["ok"] for r in m) / len(m) for m in strata.values()
    )
    pool = [([r["ok"] for r in m], sum(r[group] for r in m)) for m in strata.values()]
    rng, extreme = random.Random(seed), 0
    for _ in range(rounds):
        total = sum(sum(rng.sample(oks, k)) for oks, k in pool)
        extreme += abs(total - expected) >= abs(observed - expected) - 1e-9
    ratio = num / den if den else float("inf")
    print(
        f"  adjusted for project and size: MH OR={ratio:.2f}, p={(extreme + 1) / (rounds + 1):.4f}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    args = parser.parse_args()
    with (HERE / "context-per-class.csv").open(encoding="utf-8") as handle:
        context = {(r["project"], r["class"]): r for r in csv.DictReader(handle)}
    published = args.repo / "docs/benchmarks/compile-rate/per-test.csv"
    outcomes = {"as generated": {}}
    with published.open(encoding="utf-8") as handle:
        for r in csv.DictReader(handle):
            outcomes["as generated"][r["project"], r["test"]] = r["status"] == "ok"
    fixes = HERE / "format-fixes.csv"
    if fixes.exists():
        with fixes.open(encoding="utf-8") as handle:
            data = list(csv.DictReader(handle))
        outcomes["after both format fixes"] = {
            (r["project"], r["test"]): r["package_code"] == "ok" for r in data
        }
    for title, outcome in outcomes.items():
        rows = []
        for (project, test), ok in outcome.items():
            found = context.get((project, Path(test).stem.removesuffix("Test")))
            if not found:
                continue
            same, other = int(found["same"]), int(found["other"])
            got_same, got_other = int(found["same_in_prompt"]), int(found["other_in_prompt"])
            rows.append(
                {
                    "project": project,
                    "ok": bool(ok),
                    "loc": int(found["loc"]),
                    "uses": same + other,
                    "missing": same + other - got_same - got_other,
                    "missing_same": same > got_same,
                    "complete": same + other == got_same + got_other,
                }
            )
        print(f"== {title}: {len(rows)} tests with a known class")
        describe("uses no project type", [r for r in rows if not r["uses"]])
        users = [r for r in rows if r["uses"]]
        describe("uses project types", users)
        describe("  all of them in the prompt", [r for r in users if r["complete"]])
        describe("  one missing", [r for r in users if r["missing"] == 1])
        describe("  two or three missing", [r for r in users if 2 <= r["missing"] <= 3])
        describe("  four or more missing", [r for r in users if r["missing"] >= 4])
        stratified(users, "complete")


if __name__ == "__main__":
    main()

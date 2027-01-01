"""Compare the tests a model writes with no context, the June 2026 context and the current one.

Every class gets one generation per arm. All arms share the class source, the
instructions, the model and its settings, so only the project context differs:

* ``none``: no project context
* ``before``: the context of the June 2026 runs, built with the code of that time
* ``after``: the context of the current code

Steps:
    python scripts/context_experiment.py prepare  --workdir /tmp/compile-rate
    python scripts/context_experiment.py generate --workdir /tmp/compile-rate --limit 2
    python scripts/context_experiment.py generate --workdir /tmp/compile-rate
    python scripts/context_experiment.py evaluate --workdir /tmp/compile-rate

``prepare`` and ``evaluate`` make no model calls. ``prepare`` freezes the prompts and
their hashes, and ``generate`` refuses to run if a prompt changed. ``generate`` can be
stopped and repeated: it only asks for the replies that are missing.

Requires git, Maven and a JDK, like ``measure_compile_rate.py``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
for folder in (REPO_ROOT, REPO_ROOT / "scripts"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import measure_compile_rate as compile_rate
import measure_context_coverage as coverage

from core.java_output import GenerationError, ensure_package, extract_java_code

EXPERIMENT_DIR = REPO_ROOT / "docs" / "benchmarks" / "context-before-after"
ARMS = ["none", "before", "after"]
VERSIONS = ["as_generated", "with_package"]
# Last commit before the context fixes. The June batches set no limit, so the default of 10 applied.
BEFORE_COMMIT = "e0adca7"
BEFORE_LIMIT = 10
AFTER_LIMIT = 30
SAMPLE_SIZE = 100
SEED = 2027
MIN_PER_PROJECT = 5
BOOTSTRAP_SAMPLES = 10_000
# The model and settings of the June 2026 runs. NVIDIA, which served them, retired the model.
PROVIDER = "openrouter"
MODEL = "meta-llama/llama-3.3-70b-instruct"
HOST = "coreweave/fp16"
TEMPERATURE = 0.3
MAX_TOKENS = 4096
# Wrong key, no credit, no access, or unknown or retired model: every other call would fail too.
FATAL_STATUS = {401, 402, 403, 404, 410}

BUILD_CONTEXTS = """
import contextlib, json, sys
sys.path.insert(0, sys.argv[1])
from core.prompt_builder import PromptBuilder
from rag.retriever import DependencyResolver, JavaFileRetriever
contexts = {}
with contextlib.redirect_stdout(sys.stderr):
    request = json.load(sys.stdin)
    for root, files in request["files"].items():
        retriever = JavaFileRetriever(root)
        builder = PromptBuilder(retriever, DependencyResolver(retriever))
        for path in files:
            _, contexts[path] = builder.build_prompt(path, max_dependencies=request["limit"])
json.dump(contexts, sys.stdout)
"""


@dataclass
class Case:
    """One sampled class. ``source`` is relative to the working directory."""

    project: str
    name: str
    source: str
    package: str
    hashes: dict[str, str] = field(default_factory=dict)


def digest(code: str, context: str) -> str:
    return hashlib.sha256(f"{code}\0{context}".encode()).hexdigest()


def write_text(path: Path, text: str) -> None:
    """Write a file in one step, so an interrupted run leaves no partial reply."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def prompt_path(root: Path, arm: str, case: Case) -> Path:
    return root / "prompts" / arm / case.project / f"{case.name}.txt"


def reply_path(root: Path, arm: str, case: Case) -> Path:
    return root / "replies" / arm / case.project / f"{case.name}.txt"


def save_cases(root: Path, cases: list[Case]) -> None:
    rows = [
        {
            "project": case.project,
            "class": case.name,
            "source": case.source,
            "package": case.package,
        }
        | {f"{arm}_sha256": case.hashes[arm] for arm in ARMS}
        for case in cases
    ]
    compile_rate.write_csv(root / "classes.csv", rows)


def load_cases(root: Path) -> list[Case]:
    with (root / "classes.csv").open(encoding="utf-8") as handle:
        return [
            Case(
                row["project"],
                row["class"],
                row["source"],
                row["package"],
                {arm: row[f"{arm}_sha256"] for arm in ARMS},
            )
            for row in csv.DictReader(handle)
        ]


# --- prepare ---


def eligible_classes(workdir: Path) -> dict[str, dict[str, Path]]:
    """Return, by project, the benchmark classes that use other project types."""
    names: dict[str, set[str]] = {}
    with coverage.PER_TEST_CSV.open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            name = Path(row["test"]).stem.removesuffix("Test")
            names.setdefault(row["project"], set()).add(name)

    eligible: dict[str, dict[str, Path]] = {}
    for project, wanted in names.items():
        files: dict[str, Path] = {}
        for path in sorted((workdir / "src" / project).rglob("*.java")):
            if "/src/test/" not in path.as_posix():
                files.setdefault(path.stem, path)
        eligible[project] = {
            name: files[name]
            for name in sorted(wanted & files.keys())
            if coverage.used_types(
                files[name].read_text(encoding="utf-8", errors="ignore"), files.keys() - {name}
            )
        }
    return eligible


def sample_classes(candidates: dict[str, list[str]], size: int, seed: int) -> list[tuple[str, str]]:
    """Draw classes in proportion to project size, with a minimum for small projects."""
    total = sum(map(len, candidates.values()))
    if size < MIN_PER_PROJECT * len(candidates):
        raise SystemExit(f"Use at least {MIN_PER_PROJECT * len(candidates)} classes.")
    if size > total:
        raise SystemExit(f"Asked for {size} classes, but only {total} can be used.")
    share = {project: size * len(names) / total for project, names in candidates.items()}
    quota = {
        project: min(len(names), max(MIN_PER_PROJECT, math.floor(share[project])))
        for project, names in candidates.items()
    }
    while sum(quota.values()) != size:
        step = 1 if sum(quota.values()) < size else -1
        open_projects = [
            project
            for project, names in candidates.items()
            if (quota[project] < len(names) if step > 0 else quota[project] > MIN_PER_PROJECT)
        ]
        # Correct the project that is farthest from its proportional share.
        project = max(open_projects, key=lambda p: step * (share[p] - quota[p]))
        quota[project] += step
    generator = random.Random(seed)
    return [
        (project, name)
        for project, names in candidates.items()
        for name in sorted(generator.sample(sorted(names), quota[project]))
    ]


def build_contexts(code_dir: Path, files: dict[str, list[str]], limit: int) -> dict[str, str]:
    """Build the context of each file with the version of the code in ``code_dir``."""
    result = subprocess.run(
        [sys.executable, "-c", BUILD_CONTEXTS, str(code_dir)],
        input=json.dumps({"files": files, "limit": limit}),
        capture_output=True,
        text=True,
        cwd=code_dir,
        # The old code cuts an unordered set, so its result depends on this value.
        env={**os.environ, "PYTHONHASHSEED": "0"},
    )
    if result.returncode != 0:
        raise SystemExit(f"Could not build the contexts in {code_dir}:\n{result.stderr[-2000:]}")
    return json.loads(result.stdout)


def prepare(root: Path, workdir: Path, size: int, seed: int) -> list[Case]:
    """Sample the classes and freeze the three prompts of each one."""
    for project in compile_rate.PROJECTS:
        compile_rate.prepare_project(project, workdir)
    eligible = eligible_classes(workdir)
    sample = sample_classes({p: list(names) for p, names in eligible.items()}, size, seed)
    files: dict[str, list[str]] = {}
    for project, name in sample:
        files.setdefault(str(workdir / "src" / project), []).append(str(eligible[project][name]))

    with tempfile.TemporaryDirectory(prefix="context_before_") as old_code:
        archive = subprocess.run(
            ["git", "archive", BEFORE_COMMIT, "core", "rag"],
            cwd=REPO_ROOT,
            capture_output=True,
            check=True,
        )
        subprocess.run(["tar", "-x", "-C", old_code], input=archive.stdout, check=True)
        before = build_contexts(Path(old_code), files, BEFORE_LIMIT)
    after = build_contexts(REPO_ROOT, files, AFTER_LIMIT)

    cases = []
    for project, name in sample:
        path = eligible[project][name]
        code = path.read_text(encoding="utf-8")
        case = Case(project, name, path.relative_to(workdir).as_posix(), coverage.package_of(code))
        contexts = {"none": "", "before": before[str(path)], "after": after[str(path)]}
        for arm, context in contexts.items():
            write_text(prompt_path(root, arm, case), context)
            case.hashes[arm] = digest(code, context)
        cases.append(case)
    save_cases(root, cases)
    settings = {
        "classes": len(cases),
        "eligible_classes": sum(map(len, eligible.values())),
        "seed": seed,
        "before": {"commit": BEFORE_COMMIT, "max_dependencies": BEFORE_LIMIT},
        "after": {"max_dependencies": AFTER_LIMIT},
    }
    write_text(root / "settings.json", json.dumps(settings, indent=2) + "\n")
    return cases


# --- generate ---


def generate(root: Path, workdir: Path, client, arms: list[str], jobs: int, limit=None) -> int:
    """Ask for every missing reply and return how many are still missing."""
    calls = []
    for case in load_cases(root)[:limit]:
        code = (workdir / case.source).read_text(encoding="utf-8")
        for arm in arms:
            context = prompt_path(root, arm, case).read_text(encoding="utf-8")
            if digest(code, context) != case.hashes[arm]:
                raise SystemExit(f"The {arm} prompt of {case.name} changed. Run prepare again.")
            if not reply_path(root, arm, case).exists():
                calls.append((case, arm, code, context))
    # Mixed order, so a slow or changing service does not affect only one arm.
    random.Random(SEED).shuffle(calls)

    stopped = threading.Event()

    def ask(call: tuple[Case, str, str, str]) -> bool:
        case, arm, code, context = call
        if stopped.is_set():
            return False
        try:
            reply = client.generate_test(code, context)
        except Exception as error:
            status = getattr(error, "status_code", None)
            reason = f"{type(error).__name__} {status or ''}".strip()
            print(f"{arm} {case.project}/{case.name}: {reason}", file=sys.stderr)
            if status in FATAL_STATUS:
                print(
                    "Stopping: check the API key, the credit and the model name.", file=sys.stderr
                )
                stopped.set()
            return False
        write_text(reply_path(root, arm, case), reply or "")
        print(f"{arm} {case.project}/{case.name}: saved", flush=True)
        return True

    with ThreadPoolExecutor(jobs) as pool:
        return sum(not saved for saved in pool.map(ask, calls))


def create_client(provider: str, model: str, host: str | None = None):
    from llm.client_new import LLMClient, LLMConfig

    if (provider == "openrouter") != bool(host):
        raise SystemExit("OpenRouter needs one --host, and other providers accept none.")
    config = LLMConfig(
        provider=provider,
        model=model,
        temperature=TEMPERATURE,
        max_tokens=MAX_TOKENS,
        provider_order=[host] if host else None,
    )
    if not config.api_key:
        raise SystemExit(f"No API key for {provider}. Add it to .env first.")
    return LLMClient(config)


def run_settings(client, provider: str, model: str, host: str | None = None) -> dict:
    """Describe everything that shapes a reply, apart from the frozen prompts."""
    # The marks show where the class and its context go, so their position counts too.
    instructions = client.adapter.build_user_prompt("<code>", "<context>")
    return {
        "provider": provider,
        "model": model,
        "host": host,
        "temperature": TEMPERATURE,
        "max_tokens": MAX_TOKENS,
        "instructions_sha256": digest(client.adapter.build_system_prompt(), instructions),
    }


def check_settings(root: Path, settings: dict) -> None:
    """Record the settings, and refuse to add replies made with different ones."""
    path = root / "model.json"
    has_replies = any((root / "replies").rglob("*.txt"))
    if has_replies and json.loads(path.read_text(encoding="utf-8")) != settings:
        raise SystemExit(f"The saved replies used other settings. See {path}.")
    write_text(path, json.dumps(settings, indent=2) + "\n")


# --- evaluate ---


def versions_of(reply: Path, package: str) -> dict[str, str] | None:
    """Return the test as generated and with its package line, or None without Java."""
    try:
        code = extract_java_code(reply.read_text(encoding="utf-8"))
    except GenerationError:
        return None
    return {"as_generated": code, "with_package": ensure_package(code, package)}


def evaluate(
    root: Path,
    classpaths: dict[str, str],
    arms: list[str],
    jobs: int,
    missing_as_failure: bool = False,
) -> list[dict]:
    """Compile both versions of every reply. An unusable reply is a failure."""
    cells = [(case, arm) for case in load_cases(root) for arm in arms]
    missing = sum(not reply_path(root, arm, case).exists() for case, arm in cells)
    if missing and not missing_as_failure:
        raise SystemExit(f"{missing} replies are missing. Run generate again.")

    def measure(cell: tuple[Case, str]) -> list[dict]:
        case, arm = cell
        reply = reply_path(root, arm, case)
        versions = versions_of(reply, case.package) if reply.exists() else None
        failure = {"status": "no_java" if reply.exists() else "no_reply"}
        rows = []
        for version in VERSIONS:
            outcome = {"errors": 0, "first_error": "", **failure}
            if versions:
                with tempfile.TemporaryDirectory(prefix="context_test_") as folder:
                    test = Path(folder) / f"{case.name}Test.java"
                    test.write_text(versions[version], encoding="utf-8")
                    outcome = compile_rate.compile_test(test, classpaths[case.project])
            cell_id = {"project": case.project, "class": case.name, "arm": arm, "version": version}
            rows.append({**cell_id, **outcome})
        return rows

    with ThreadPoolExecutor(jobs) as pool:
        return [row for rows in pool.map(measure, cells) for row in rows]


def compare(rows: list[dict], first: str, second: str, version: str) -> dict:
    """Compare the compile rate of two arms over the same classes."""
    compiled: dict[str, dict[tuple[str, str], bool]] = {first: {}, second: {}}
    for row in rows:
        if row["version"] == version and row["arm"] in compiled:
            compiled[row["arm"]][row["project"], row["class"]] = row["status"] == "ok"
    pairs = [(compiled[first][key], compiled[second][key]) for key in compiled[first]]
    count = len(pairs)
    changes = [after - before for before, after in pairs]
    gained, lost = changes.count(1), changes.count(-1)
    generator = random.Random(SEED)
    means = sorted(
        100 * sum(generator.choices(changes, k=count)) / count for _ in range(BOOTSTRAP_SAMPLES)
    )
    return {
        "comparison": f"{first} -> {second}",
        "version": version,
        "classes": count,
        f"{first}_pct": round(100 * sum(before for before, _ in pairs) / count, 1),
        f"{second}_pct": round(100 * sum(after for _, after in pairs) / count, 1),
        "difference": round(100 * sum(changes) / count, 1),
        "ci95": [
            round(means[int(0.025 * BOOTSTRAP_SAMPLES)], 1),
            round(means[int(0.975 * BOOTSTRAP_SAMPLES) - 1], 1),
        ],
        "gained": gained,
        "lost": lost,
        "p_value": float(f"{mcnemar(gained, lost):.2g}"),
    }


def mcnemar(gained: int, lost: int) -> float:
    """Exact two-sided McNemar test on the classes whose result changed."""
    changed = gained + lost
    tail = sum(math.comb(changed, k) for k in range(min(gained, lost) + 1))
    return min(1.0, 2 * tail / 2**changed)


# --- command line ---


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    steps = parser.add_subparsers(dest="step", required=True)
    prepare_step = steps.add_parser("prepare", help="Sample classes and freeze their prompts.")
    prepare_step.add_argument("--size", type=int, default=SAMPLE_SIZE, help="Classes to sample.")
    prepare_step.add_argument("--seed", type=int, default=SEED)

    generate_step = steps.add_parser("generate", help="Ask the model for the missing replies.")
    generate_step.add_argument("--provider", default=PROVIDER)
    generate_step.add_argument("--model", default=MODEL)
    generate_step.add_argument(
        "--host",
        help=f"The only OpenRouter host to use (default: {HOST}). Not for other providers.",
    )
    generate_step.add_argument("--limit", type=int, help="Use only the first N classes.")

    evaluate_step = steps.add_parser("evaluate", help="Compile the replies and compare the arms.")
    evaluate_step.add_argument(
        "--missing-as-failure",
        action="store_true",
        help="Count replies the service never returned as failures instead of stopping.",
    )
    for step in (prepare_step, generate_step, evaluate_step):
        step.add_argument("--workdir", type=Path, required=True, help="Folder for the projects.")
        step.add_argument("--output", type=Path, default=EXPERIMENT_DIR)
    for step in (generate_step, evaluate_step):
        step.add_argument("--arms", nargs="+", choices=ARMS, default=ARMS)
        step.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args(argv)
    workdir, root = args.workdir.resolve(), args.output.resolve()

    if args.step == "prepare":
        if (root / "replies").exists():
            raise SystemExit(f"{root / 'replies'} exists. Move it before changing the prompts.")
        cases = prepare(root, workdir, args.size, args.seed)
        print(f"{len(cases)} classes: {dict(Counter(case.project for case in cases))}")
        for arm in ARMS:
            sizes = [
                (workdir / case.source).stat().st_size + prompt_path(root, arm, case).stat().st_size
                for case in cases
            ]
            print(f"{arm}: about {sum(sizes) // 4:,} input tokens, largest {max(sizes) // 4:,}")
        return 0

    if args.step == "generate":
        host = args.host or (HOST if args.provider == "openrouter" else None)
        client = create_client(args.provider, args.model, host)
        check_settings(root, run_settings(client, args.provider, args.model, host))
        missing = generate(root, workdir, client, args.arms, args.jobs, args.limit)
        print(f"{missing} replies missing." if missing else "All replies saved.")
        return 1 if missing else 0

    libraries = compile_rate.test_libraries_classpath(workdir)
    classpaths = {
        project: os.pathsep.join([compile_rate.prepare_project(project, workdir), libraries])
        for project in {case.project for case in load_cases(root)}
    }
    rows = evaluate(root, classpaths, args.arms, args.jobs, args.missing_as_failure)
    compile_rate.write_csv(root / "per-test.csv", rows)
    # An unmeasured test is not a failed one, so rates that include it would be wrong.
    unmeasured = sum(row["status"] == compile_rate.NOT_MEASURED for row in rows)
    if unmeasured:
        (root / "summary.json").unlink(missing_ok=True)
        print(f"{unmeasured} tests could not be measured. No summary written.", file=sys.stderr)
        return 1
    pairs = [(a, b) for i, a in enumerate(args.arms) for b in args.arms[i + 1 :]]
    summary = [compare(rows, a, b, version) for version in VERSIONS for a, b in pairs]
    write_text(root / "summary.json", json.dumps(summary, indent=2) + "\n")
    for result in summary:
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

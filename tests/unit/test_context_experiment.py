"""Tests for scripts/context_experiment.py."""

import csv
import functools
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "context_experiment.py"
spec = importlib.util.spec_from_file_location("context_experiment", SCRIPT)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)

TEST_REPLY = "```java\nclass ATest { @Test void a() { } }\n```"


def candidates(**sizes):
    return {project: [f"C{i}" for i in range(size)] for project, size in sizes.items()}


def test_sample_is_repeatable_and_follows_project_sizes():
    pool = candidates(small=6, medium=100, large=300)

    sample = module.sample_classes(pool, size=40, seed=7)

    assert sample == module.sample_classes(pool, size=40, seed=7)
    assert sample != module.sample_classes(pool, size=40, seed=8)
    counts = {project: sum(p == project for p, _ in sample) for project in pool}
    assert sum(counts.values()) == 40 == len(set(sample))
    assert counts["small"] == module.MIN_PER_PROJECT
    assert counts["large"] > 2 * counts["medium"]


@pytest.mark.parametrize(("size", "message"), [(7, "only 6"), (4, "at least 5")])
def test_impossible_sample_size_is_rejected(size, message):
    with pytest.raises(SystemExit, match=message):
        module.sample_classes(candidates(small=6), size=size, seed=1)


@pytest.fixture
def experiment(tmp_path):
    """Two frozen classes with a context for each arm."""
    root = tmp_path / "experiment"
    source = tmp_path / "A.java"
    source.write_text("package a;\npublic class A { }")
    classes = [
        module.Case("demo", name, str(source), "a", dict.fromkeys(module.ARMS, ""))
        for name in ("A", "B")
    ]
    for case in classes:
        for arm in module.ARMS:
            module.write_text(module.prompt_path(root, arm, case), f"{arm} context")
            case.hashes[arm] = module.digest(source.read_text(), f"{arm} context")
    module.save_cases(root, classes)
    return root


class FakeClient:
    def __init__(self, fail_on=()):
        self.calls = []
        self.fail_on = fail_on

    def generate_test(self, code, context):
        self.calls.append(context)
        if context in self.fail_on:
            raise ConnectionError("rate limit")
        return TEST_REPLY


def test_generate_saves_each_reply_and_only_repeats_missing_ones(experiment, tmp_path):
    first = FakeClient(fail_on={"after context"})
    missing = module.generate(experiment, tmp_path, first, module.ARMS, jobs=1)

    assert (len(first.calls), missing) == (6, 2)
    second = FakeClient()
    assert module.generate(experiment, tmp_path, second, module.ARMS, jobs=1) == 0
    assert second.calls == ["after context"] * 2


@pytest.mark.parametrize("status", [401, 402, 403, 404, 410])
def test_generate_stops_when_every_call_would_fail(experiment, tmp_path, capsys, status):
    client = FakeClient()

    def refuse(code, context):
        client.calls.append(context)
        error = RuntimeError("secret detail")
        error.status_code = status
        raise error

    client.generate_test = refuse

    assert module.generate(experiment, tmp_path, client, module.ARMS, jobs=1) == 6
    assert len(client.calls) == 1
    shown = capsys.readouterr().err
    assert str(status) in shown and "secret detail" not in shown


def test_settings_can_change_until_a_reply_exists(experiment):
    module.check_settings(experiment, {"model": "typo"})
    module.check_settings(experiment, {"model": "right"})
    module.write_text(module.reply_path(experiment, "after", module.load_cases(experiment)[0]), "")

    module.check_settings(experiment, {"model": "right"})
    with pytest.raises(SystemExit, match="other settings"):
        module.check_settings(experiment, {"model": "other"})
    assert json.loads((experiment / "model.json").read_text()) == {"model": "right"}


def test_run_settings_change_with_the_instructions():
    class Adapter:
        def __init__(self, rules):
            self.rules = rules

        def build_system_prompt(self):
            return self.rules

        def build_user_prompt(self, code, context):
            return f"{code} {context}"

    def settings(rules):
        return module.run_settings(type("Client", (), {"adapter": Adapter(rules)})(), "p", "m")

    assert settings("a") == settings("a")
    assert settings("a")["instructions_sha256"] != settings("b")["instructions_sha256"]


@pytest.mark.parametrize(
    "arguments",
    [["evaluate", "--limit", "2"], ["prepare", "--arms", "after"], ["generate", "--seed", "1"]],
)
def test_options_of_another_step_are_rejected(arguments, tmp_path, capsys):
    with pytest.raises(SystemExit) as stop:
        module.main([*arguments, "--workdir", str(tmp_path), "--output", str(tmp_path)])

    assert stop.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_no_summary_is_written_when_a_test_could_not_be_measured(
    monkeypatch, experiment, tmp_path, capsys
):
    for arm in module.ARMS:
        for case in module.load_cases(experiment):
            module.write_text(module.reply_path(experiment, arm, case), TEST_REPLY)
    outcome = {"status": "ok", "errors": 0, "first_error": ""}
    monkeypatch.setattr(module.compile_rate, "test_libraries_classpath", lambda workdir: "")
    monkeypatch.setattr(module.compile_rate, "prepare_project", lambda project, workdir: "")
    monkeypatch.setattr(module.compile_rate, "compile_test", lambda test, classpath: outcome)
    command = ["evaluate", "--workdir", str(tmp_path), "--output", str(experiment)]

    assert module.main(command) == 0
    assert (experiment / "summary.json").exists()

    outcome["status"] = module.compile_rate.NOT_MEASURED
    assert module.main(command) == 1
    assert not (experiment / "summary.json").exists()
    assert (experiment / "per-test.csv").exists()
    assert "12 tests could not be measured" in capsys.readouterr().err


def test_create_client_needs_a_key(monkeypatch):
    import llm.client_new

    monkeypatch.setattr(
        llm.client_new, "LLMConfig", lambda **options: type("Config", (), {"api_key": None})()
    )

    with pytest.raises(SystemExit, match="No API key for nvidia"):
        module.create_client("nvidia", "m")


def test_the_host_is_pinned_and_recorded(monkeypatch):
    import llm.client_new as clients

    with_key = functools.partial(clients.LLMConfig, api_key="k")
    monkeypatch.setattr(clients, "LLMConfig", with_key)
    pinned = module.create_client("openrouter", "m", "coreweave/fp16")

    assert pinned.adapter.config.provider_order == ["coreweave/fp16"]
    settings = module.run_settings(pinned, "openrouter", "m", "coreweave/fp16")
    assert settings["host"] == "coreweave/fp16"


def test_openrouter_needs_a_host():
    with pytest.raises(SystemExit, match="host"):
        module.create_client("openrouter", "m")


def test_a_host_is_only_for_openrouter():
    with pytest.raises(SystemExit, match="host"):
        module.create_client("nvidia", "m", "coreweave/fp16")


def test_generate_refuses_a_prompt_that_changed(experiment, tmp_path):
    case = module.load_cases(experiment)[0]
    module.prompt_path(experiment, "after", case).write_text("edited")

    with pytest.raises(SystemExit, match="changed"):
        module.generate(experiment, tmp_path, FakeClient(), ["after"], jobs=1)


def test_an_empty_reply_is_an_answer_not_a_lost_call(experiment, tmp_path):
    client = FakeClient()
    client.generate_test = lambda code, context: ""

    assert module.generate(experiment, tmp_path, client, ["after"], jobs=1) == 0
    cases = module.load_cases(experiment)
    assert module.versions_of(module.reply_path(experiment, "after", cases[0]), "a") is None


def test_versions_differ_only_in_the_package_line(tmp_path):
    reply = tmp_path / "reply.txt"
    reply.write_text(TEST_REPLY)

    versions = module.versions_of(reply, "a.b")

    assert versions["as_generated"] == "class ATest { @Test void a() { } }"
    assert versions["with_package"] == "package a.b;\n\n" + versions["as_generated"]


def rows_for(outcomes):
    """Build rows from ``{arm: "1101"}``, one character per class."""
    return [
        {
            "project": "p",
            "class": str(i),
            "arm": arm,
            "version": "with_package",
            "status": "ok" if flag == "1" else "semantic",
        }
        for arm, flags in outcomes.items()
        for i, flag in enumerate(flags)
    ]


def test_compare_uses_the_same_classes_in_both_arms():
    rows = rows_for({"before": "1000000000", "after": "0111111110"})

    result = module.compare(rows, "before", "after", "with_package")

    assert (result["classes"], result["gained"], result["lost"]) == (10, 8, 1)
    assert (result["before_pct"], result["after_pct"], result["difference"]) == (10.0, 80.0, 70.0)
    low, high = result["ci95"]
    assert 0 < low < 70 < high <= 100
    # Exact McNemar: 2 * (C(9,0) + C(9,1)) / 2**9
    assert result["p_value"] == pytest.approx(0.039)


def test_compare_without_any_difference():
    result = module.compare(rows_for({"a": "10", "b": "10"}), "a", "b", "with_package")

    assert (result["difference"], result["ci95"], result["p_value"]) == (0.0, [0.0, 0.0], 1.0)


@pytest.mark.skipif(shutil.which("javac") is None, reason="needs a JDK")
def test_evaluate_counts_replies_without_java_as_failures(experiment):
    cases = module.load_cases(experiment)
    good = "class ATest { }"
    module.write_text(module.reply_path(experiment, "before", cases[0]), "Sorry, I cannot.")
    module.write_text(module.reply_path(experiment, "after", cases[0]), good)
    module.write_text(module.reply_path(experiment, "before", cases[1]), good)
    module.write_text(module.reply_path(experiment, "after", cases[1]), good + " broken")

    rows = module.evaluate(experiment, {"demo": ""}, ["before", "after"], jobs=2)

    status = {(r["class"], r["arm"]): r["status"] for r in rows if r["version"] == "with_package"}
    assert status == {
        ("A", "before"): "no_java",
        ("A", "after"): "ok",
        ("B", "before"): "ok",
        ("B", "after"): "syntax",
    }
    assert len(rows) == 8


def test_evaluate_refuses_missing_replies_unless_they_count_as_failures(experiment):
    with pytest.raises(SystemExit, match="4 replies are missing"):
        module.evaluate(experiment, {"demo": ""}, ["before", "after"], jobs=1)

    rows = module.evaluate(
        experiment, {"demo": ""}, ["before", "after"], jobs=1, missing_as_failure=True
    )
    assert {row["status"] for row in rows} == {"no_reply"}


def test_contexts_come_from_the_given_version_of_the_code(tmp_path):
    """The subprocess must import the code in ``code_dir``, not this checkout."""
    for package in ("core", "rag"):
        (tmp_path / "old" / package).mkdir(parents=True)
        (tmp_path / "old" / package / "__init__.py").write_text("")
    (tmp_path / "old/core/prompt_builder.py").write_text(
        "class PromptBuilder:\n"
        "    def __init__(self, retriever, resolver): pass\n"
        "    def build_prompt(self, path, max_dependencies):\n"
        "        return '', f'old {path} {max_dependencies}'\n"
    )
    (tmp_path / "old/rag/retriever.py").write_text(
        "class JavaFileRetriever:\n    def __init__(self, root): pass\n"
        "class DependencyResolver:\n    def __init__(self, retriever): pass\n"
    )

    assert module.build_contexts(tmp_path / "old", {"root": ["A.java", "B.java"]}, 5) == {
        "A.java": "old A.java 5",
        "B.java": "old B.java 5",
    }


def test_published_class_list_is_complete():
    with (module.EXPERIMENT_DIR / "classes.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    settings = json.loads((module.EXPERIMENT_DIR / "settings.json").read_text())

    assert len(rows) == settings["classes"] == 100
    assert all(row[f"{arm}_sha256"] for row in rows for arm in module.ARMS)


def test_frozen_before_arm_uses_the_limit_of_the_june_runs():
    """The June batches set no limit, so the default of 10 applied."""
    settings = json.loads((module.EXPERIMENT_DIR / "settings.json").read_text())

    assert module.BEFORE_LIMIT == 10
    assert settings["before"] == {"commit": module.BEFORE_COMMIT, "max_dependencies": 10}
    assert settings["after"] == {"max_dependencies": module.AFTER_LIMIT}

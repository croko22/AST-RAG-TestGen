"""Unit tests for CLI flag handling in main module."""

from argparse import Namespace
from pathlib import Path

import pytest

import main
from cli.parser import build_arg_parser


class TestMainCli:
    @pytest.mark.parametrize("flag", ["--enable-metainfo-db", "--enable-reftest-parity"])
    def test_removed_feature_flags_are_not_accepted(self, flag):
        parser = build_arg_parser()

        with pytest.raises(SystemExit):
            parser.parse_args(["service.java", "project/", flag])

    def test_generation_flags_keep_their_defaults(self):
        parser = build_arg_parser()

        args = parser.parse_args(["service.java", "project/"])

        assert args.java_file == "service.java"
        assert args.project_path == "project/"
        assert args.print is False

    def test_main_exits_when_java_file_is_missing(self, monkeypatch, capsys):
        args = Namespace(
            java_file="missing.java",
            project_path="project/",
            output="./tests_generados",
            max_deps=10,
            provider="anthropic",
            model="claude-3-5-sonnet-20241022",
            print=False,
        )

        class DummyParser:
            def parse_args(self):
                return args

        monkeypatch.setattr("cli.legacy.build_arg_parser", lambda: DummyParser())
        monkeypatch.setattr(
            Path,
            "exists",
            lambda p: False if str(p) == "missing.java" else True,
        )

        exit_code = main.main()

        assert exit_code == 1
        err = capsys.readouterr().err
        assert "Java file not found: missing.java" in err

    def test_main_exits_when_project_path_is_missing(self, monkeypatch, capsys):
        args = Namespace(
            java_file="service.java",
            project_path="missing-project/",
            output="./tests_generados",
            max_deps=10,
            provider="anthropic",
            model="claude-3-5-sonnet-20241022",
            print=False,
        )

        class DummyParser:
            def parse_args(self):
                return args

        monkeypatch.setattr("cli.legacy.build_arg_parser", lambda: DummyParser())
        monkeypatch.setattr(
            Path,
            "exists",
            lambda p: False if str(p) == "missing-project" else True,
        )

        exit_code = main.main()

        assert exit_code == 1
        err = capsys.readouterr().err
        assert "Project path not found: missing-project/" in err

    def test_main_runs_generator_and_prints_output_when_requested(self, monkeypatch, capsys):
        args = Namespace(
            java_file="service.java",
            project_path="project/",
            output="./tests_generados",
            max_deps=3,
            provider="openai",
            model="gpt-4-turbo",
            print=True,
        )

        class DummyParser:
            def parse_args(self):
                return args

        monkeypatch.setattr("cli.legacy.build_arg_parser", lambda: DummyParser())
        monkeypatch.setattr(Path, "exists", lambda _: True)

        def fake_generate_test_for_file(**kwargs):
            assert kwargs["java_file_path"] == "service.java"
            assert kwargs["java_project_path"] == "project/"
            assert kwargs["output_dir"] == "./tests_generados"
            assert kwargs["max_dependencies"] == 3
            assert kwargs["llm_provider"] == "openai"
            assert kwargs["llm_model"] == "gpt-4-turbo"
            assert "enable_metainfo_db" not in kwargs
            assert "enable_reftest_parity" not in kwargs
            from orchestration.generator import GenerationResult

            return GenerationResult(
                test_code="public class ServiceTest {}",
                output_path="./tests_generados/serviceTest.java",
            )

        monkeypatch.setattr(
            "orchestration.generator.generate_test_for_file", fake_generate_test_for_file
        )

        exit_code = main.main()

        assert exit_code == 0
        output = capsys.readouterr().out
        assert "public class ServiceTest {}" in output
        assert "Test saved to ./tests_generados/serviceTest.java" in output

    def test_main_exits_when_generation_raises_exception(self, monkeypatch, capsys):
        args = Namespace(
            java_file="service.java",
            project_path="project/",
            output="./tests_generados",
            max_deps=10,
            provider="anthropic",
            model="claude-3-5-sonnet-20241022",
            print=False,
        )

        class DummyParser:
            def parse_args(self):
                return args

        monkeypatch.setattr("cli.legacy.build_arg_parser", lambda: DummyParser())
        monkeypatch.setattr(Path, "exists", lambda _: True)

        def fake_generate_test_for_file(**_):
            raise RuntimeError("boom")

        monkeypatch.setattr(
            "orchestration.generator.generate_test_for_file", fake_generate_test_for_file
        )

        exit_code = main.main()

        assert exit_code == 1
        assert "Error: boom" in capsys.readouterr().err
